"""Pair only the owner's private chat via a short-lived local challenge."""
import getpass
import hmac
import re
import secrets
import time
from pathlib import Path
from services import http, read_config, save_json

def main():
    root=Path(__file__).resolve().parent/"var"
    token=getpass.getpass("Токен от BotFather (ввод скрыт): ").strip()
    if not re.fullmatch(r"\d+:[A-Za-z0-9_-]+",token):raise SystemExit("Некорректный формат токена")
    base="https://api.telegram.org/bot"+token+"/"
    info=http(base+"getMe")
    phrase="/pair "+secrets.token_urlsafe(12)
    print("Открой личный чат https://t.me/"+info["result"]["username"]+" и в течение трёх минут отправь боту:\n"+phrase)
    offset=0;deadline=time.monotonic()+180
    while time.monotonic()<deadline:
        batch=http(base+"getUpdates","POST",{"timeout":5,"offset":offset,"allowed_updates":["message"]})
        for item in batch["result"]:
            offset=item["update_id"]+1;m=item.get("message",{});chat=m.get("chat",{})
            if chat.get("type")=="private" and chat.get("id")==m.get("from",{}).get("id") and hmac.compare_digest(m.get("text","").encode(),phrase.encode()):
                cfg=read_config(root);cfg.update(telegram_token=token,telegram_chat=str(chat["id"]))
                save_json(root/"config.json",cfg)
                print("Личный чат подключён.");return
        time.sleep(1)
    raise SystemExit("Срок фразы истёк. Запусти настройку снова.")
if __name__=="__main__":main()

