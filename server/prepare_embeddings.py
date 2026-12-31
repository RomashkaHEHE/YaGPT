"""Optional, isolated CPU models for the YaGPT embedding socket. Run as yagpt."""
from pathlib import Path
import hashlib
import os
import subprocess
import tempfile
import urllib.request
import venv

ROOT=Path('/var/lib/yagpt/knowledge-model')
FILES=[
    ('model_quantized.onnx','Xenova/multilingual-e5-small','761b726dd34fb83930e26aab4e9ac3899aa1fa78',
     'onnx/model_quantized.onnx','f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193'),
    ('sentencepiece.bpe.model','intfloat/multilingual-e5-small','614241f622f53c4eeff9890bdc4f31cfecc418b3',
     'onnx/sentencepiece.bpe.model','cfc8146abe2a0488e9e2a0c56de7952f7c11ab059eca145a0a727afce0db2865'),
    ('rank.onnx','cross-encoder/mmarco-mMiniLMv2-L12-H384-v1','1427fd652930e4ba29e8149678df786c240d8825',
     'onnx/model_quint8_avx2.onnx','6c2513767fb63d008a4377bef7a7a3555433d9436342bb53e35a3a72ffc52d4b')]


def copy_and_check(stream,expected,output=None):
    checksum=hashlib.sha256()
    for block in iter(lambda:stream.read(524288),b''):
        checksum.update(block)
        if output is not None:output.write(block)
    if checksum.hexdigest()!=expected:raise ValueError("Unexpected model checksum")


def main():
    if os.getuid()==0:raise SystemExit('Run as yagpt')
    os.umask(0o077)
    ROOT.mkdir(mode=0o700,parents=True,exist_ok=True)
    env=ROOT/'venv'
    if not (env/'bin/python').exists():
        venv.EnvBuilder(with_pip=True,symlinks=True).create(env)
    subprocess.run([env/'bin/python','-m','pip','install','--only-binary=:all:',
                    'onnxruntime==1.23.2','numpy==2.2.6','sentencepiece==0.2.1'],check=True)
    for name,model,revision,path,sha in FILES:
        target=ROOT/name
        if target.exists():
            with target.open('rb') as f:copy_and_check(f,sha)
            continue
        url=f'https://huggingface.co/{model}/resolve/{revision}/{path}'
        with tempfile.TemporaryDirectory(dir=ROOT) as td:
            tmp=Path(td)/name
            with urllib.request.urlopen(url,timeout=60) as stream,tmp.open('wb') as out:
                copy_and_check(stream,sha,out)
            tmp.replace(target)


if __name__=='__main__':main()
