"""YaGPT: inspect the Midi or explicitly send one supported action."""
import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

import pywintypes
import vault


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(path, token, body=None):
    req = urllib.request.Request("https://api.iot.yandex.net/v1.0/" + path,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with urllib.request.build_opener(NoRedirect).open(req, timeout=12) as response:
        return json.load(response)


def check(token, action=None, value=None):
    devices = request("user/info", token)["devices"]
    speakers = [d for d in devices if (d.get("device_info") or {}).get("model","") == "YNDX-00054"]
    if not speakers:
        print("API не показал Миди YNDX-00054.")
        return 1
    if action and len(speakers) != 1:
        sys.exit("Несколько Миди: команда не отправлена.")
    for speaker in speakers:
        did = speaker["id"]
        state = request("devices/" + urllib.parse.quote(did, safe=""), token)
        info = state.get("device_info") or speaker["device_info"]
        print("Миди:", state.get("state"), "ПО:", info.get("sw_version") or "не указано")
        caps = state.get("capabilities") or speaker.get("capabilities") or []
        print("Возможности API:", len(caps))
        available = {}
        for cap in caps:
            params = cap.get("parameters") or {}
            current = cap.get("state") or {}
            instance = params.get("instance") or current.get("instance")
            available[(cap["type"], instance)] = params
            print(cap["type"], instance, "retrievable:", cap.get("retrievable"))
            for operation in (cap.get("meta") or {}).get("supported_operations") or []:
                print("  ", operation.get("type"))
            if instance == "screen_brightness":
                print("Яркость:", current.get("brightness_level"), "авто:", current.get("brightness_auto_mode_enabled"))
            if instance == "led_animation":
                print("Анимации:", params.get("supported_main_animations"))
            if cap["type"] == "devices.capabilities.color_setting":
                available[(cap["type"], "scene")] = params
                print("Сцены:", [x["id"] for x in (params.get("color_scene") or {}).get("scenes", [])])
            if instance == "volume":
                print("Громкость:", current.get("value"), "диапазон:", params.get("range"))
        if not action:
            continue
        kind = "devices.capabilities." + {"volume":"range", "phrase":"quasar.server_action",
                                         "scene":"color_setting"}[action]
        if state.get("state") != "online" or (kind, action) not in available:
            sys.exit("Устройство недоступно или API не объявил эту команду.")
        if action == "volume":
            limits = available[kind, action].get("range") or {}
            if not limits or not limits["min"] <= value <= limits["max"]:
                sys.exit("Громкость за пределами объявленного диапазона.")
        command = {"instance":action, "value":value}
        if action == "scene":
            scenes = (available[kind, action].get("color_scene") or {}).get("scenes") or []
            if value not in {scene["id"] for scene in scenes}:
                sys.exit("Станция не объявила эту сцену.")
        payload = {"devices":[{"id":did, "actions":[{"type":kind, "state":command}]}]}
        result = request("devices/actions", token, payload)
        if result.get("status") == "ok" and not result.get("devices"):
            sys.exit("API вернул ok без результата устройства. Выполнение не подтверждено.")
        device = next((d for d in result.get("devices", []) if d.get("id") == did), {})
        for cap in device.get("capabilities", []):
            reply = cap.get("state") or {}
            if cap.get("type") == kind and reply.get("instance") == action:
                status = reply.get("action_result") or {}
                print("Результат:", status.get("status"), status.get("error_code", ""))
                return 0 if status.get("status") == "DONE" else 1
        sys.exit("API не подтвердил команду: " + str(result.get("error_code") or device.get("error_code") or "нет статуса"))
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--volume", type=int)
    group.add_argument("--say")
    group.add_argument("--scene", help="Световая сцена из списка станции, inactive — выключить")
    group.add_argument("--forget", action="store_true")
    args = parser.parse_args()
    try:
        if args.forget:
            vault.forget()
            sys.exit(0)
        action = "volume" if args.volume is not None else "phrase" if args.say else None
        if args.scene:
            action = "scene"
        sys.exit(check(vault.load(), action, args.scene or args.say or args.volume))
    except urllib.error.HTTPError as error:
        try:
            message = json.load(error).get("message", "")[:240]
        except (ValueError, AttributeError, TypeError):
            message = ""
        sys.exit(f"Яндекс API: HTTP {error.code}. {message}")
    except pywintypes.error:
        sys.exit("Не удалось открыть запись Windows. Запусти oauth_check.py.")
    except (OSError, ValueError, KeyError, TypeError):
        sys.exit("Не удалось получить данные. Проверь соединение и формат ответа API.")
