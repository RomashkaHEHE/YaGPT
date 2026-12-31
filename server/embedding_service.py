"""Local E5 embedding server, socket-activated with bounded idle time."""
import json
import os
import socket
import struct
from pathlib import Path

os.environ["OPENBLAS_NUM_THREADS"] = "1"
import numpy as np
import onnxruntime as rt
from sentencepiece import SentencePieceProcessor


class Encoder:
    def __init__(self, path):
        self.tokens = SentencePieceProcessor(model_file=str(path / "sentencepiece.bpe.model"))
        options = rt.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        options.enable_cpu_mem_arena = False
        options.graph_optimization_level = rt.GraphOptimizationLevel.ORT_ENABLE_EXTENDED
        self.model = rt.InferenceSession(str(path / "model_quantized.onnx"), options,
                                         providers=["CPUExecutionProvider"])
        self.ranker = None
        if (path / "rank.onnx").is_file():
            self.ranker = rt.InferenceSession(str(path / "rank.onnx"), options,
                                              providers=["CPUExecutionProvider"])

    def rank(self, query, documents):
        if self.ranker is None:return b""
        def pieces(text):
            return [n+1 if n else 3 for n in self.tokens.encode(text)]
        scores=[]
        prefix=[0,*pieces(query)[:52],2,2]
        for document in documents:
            ids=np.array([[*prefix,*pieces(document)[:176-len(prefix)],2]],dtype=np.int64)
            scores.append(float(self.ranker.run(None,{"input_ids":ids,
                                "attention_mask":np.ones_like(ids)})[0].item()))
        return struct.pack("<%df"%len(scores),*scores)

    def __call__(self, texts):
        return b"".join(self.encode(text) for text in texts)

    def encode(self, text):
        # XLM-R reserves <s>, <pad>, </s>, <unk> at indices 0..3.
        pieces = self.tokens.encode(text)[:158]
        ids = np.array([[0, *(n+1 if n else 3 for n in pieces), 2]], dtype=np.int64)
        values = self.model.run(None, {"input_ids":ids, "attention_mask":np.ones_like(ids),
                                       "token_type_ids":np.zeros_like(ids)})[0]
        pooled = values.mean(axis=1)
        pooled /= max(1e-8, np.linalg.norm(pooled))
        return np.rint(pooled*512).clip(-127,127).astype(np.int8).tobytes()


def serve():
    listener = socket.socket(fileno=3)
    encoder = Encoder(Path.cwd())
    listener.settimeout(180)
    while True:
        try:
            client, _ = listener.accept()
        except socket.timeout:
            return
        with client:
            try:
                client.settimeout(4)
                data = json.loads(client.makefile("rb").readline(65536))
                if (isinstance(data,list) and 1 <= len(data) <= 8
                    and all(isinstance(s,str) and len(s)<=3000 for s in data)):
                    if data[0].startswith("rank: "):
                        client.sendall(encoder.rank(data[0][6:],data[1:]))
                    else:
                        client.sendall(encoder(data))
            except (OSError,ValueError,TypeError):
                continue


if __name__ == "__main__":
    serve()
