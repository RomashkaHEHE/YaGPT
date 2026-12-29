local function command(text)
  local name = text:match("^начни рецепт (.+)$")
  if name then
    if #name > 180 then return "Назови блюдо короче." end
    local old = jarvis.store.get("dish:" .. name)
    jarvis.store.set("active", name)
    return (old and "Продолжаю рецепт " or "Записываю рецепт ") .. name
  end

  local item = text:match("^запомни ингредиенты (.+)$")
    or text:match("^добавь в рецепт (.+)$")
  if item then
    name = jarvis.store.get("active")
    if not name then return "Сначала скажи: начни рецепт, затем название блюда." end
    local key = "dish:" .. name
    local old = jarvis.store.get(key)
    local next_text = old and (old .. "; " .. item) or item
    -- UTF-8 bytes give a conservative bound on the spoken response.
    if #next_text + #name > 580 then
      return "Запись не добавлена. Рецепт слишком длинный для одного ответа."
    end
    jarvis.store.set(key, next_text)
    return "Записал: " .. item
  end

  name = text:match("^прочитай рецепт (.+)$") or text:match("^продиктуй рецепт (.+)$")
  if text == "прочитай рецепт" then
    name = jarvis.store.get("active")
    if not name then return "Назови блюдо." end
  end
  if not name then return nil end
  if #name > 180 then return "Назови блюдо короче." end
  local ingredients = jarvis.store.get("dish:" .. name)
  if not ingredients then return "Для этого блюда ещё нет записей." end
  return "Для рецепта «" .. name .. "» записано: " .. ingredients
end

return {command = command}
