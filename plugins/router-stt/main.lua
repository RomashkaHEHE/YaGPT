local allowed = {
  ["openai/whisper-large-v3-turbo"]=true,
  ["qwen/qwen-audio-3.1-asr-flash"]=true,
  ["qwen/qwen3-asr-1.7b"]=true,
  ["mistralai/voxtral-mini-transcribe-3-1"]=true
}
local function transcribe(req)
  local model = req.model
  if not model or model == "" then model="openai/whisper-large-v3-turbo" end
  if not allowed[model] then error("Неизвестная модель распознавания") end
  local key = jarvis.settings.api_key
  if type(key) ~= "string" or key == "" then error("Нужен ключ RouterAI") end
  if type(req.audio_b64) ~= "string" or req.audio_b64 == "" or
      req.format ~= "wav" or req.rate ~= 16000 then
    error("Ожидается WAV 16 кГц")
  end
  if #req.audio_b64 > 1000000 then error("Разбейте длинную команду на части") end
  local response = jarvis.fetch("https://routerai.ru/api/v1/audio/transcriptions", {
    method = "POST",
    timeout_ms = 12000,
    headers = {["Content-Type"]="application/json", Authorization="Bearer " .. key},
    body = jarvis.json.encode({
      model=model, language="ru",
      input_audio={format="wav", data=req.audio_b64}
    })
  })
  if not response.ok then error("RouterAI STT: HTTP " .. tostring(response.status)) end
  local result = jarvis.json.decode(response.body)
  if type(result) ~= "table" or type(result.text) ~= "string" then
    error("RouterAI не вернул текст")
  end
  return {text=result.text:match("^%s*(.-)%s*$")}
end

return {transcribe=transcribe}
