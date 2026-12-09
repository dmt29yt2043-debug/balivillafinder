"""Test the hosting configuration with a temporary TLS certificate, password and database."""
import argparse
import base64
import json
import os
from pathlib import Path
import secrets
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT=Path(__file__).resolve().parents[1]


def ports(count):
    sockets=[]
    try:
        for _ in range(count):
            sock=socket.socket()
            sock.bind(("127.0.0.1",0))
            sockets.append(sock)
        return [s.getsockname()[1] for s in sockets]
    finally:
        for sock in sockets:sock.close()


def main(caddy):
    local,mobile,https=ports(3)
    origin=f"https://127.0.0.1:{https}"
    password=secrets.token_urlsafe(20)
    proxy_key=secrets.token_urlsafe(32)
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        cert=root/"cert.pem";key=root/"key.pem"
        conf=root/"cert.conf"
        conf.write_text("[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=ext\n[dn]\nCN=127.0.0.1\n[ext]\nsubjectAltName=IP:127.0.0.1\n")
        subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","1","-config",str(conf),
                        "-keyout",str(key),"-out",str(cert)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        context=ssl.create_default_context(cafile=str(cert))
        env=dict(os.environ,VILLA_PROXY_KEY=proxy_key,SCOUT_DOMAIN=origin,SCOUT_USER="test",
                 XDG_DATA_HOME=str(root/"data"),XDG_CONFIG_HOME=str(root/"config"))
        env["SCOUT_PASSWORD_HASH"]=subprocess.check_output([caddy,"hash-password"],input=password.encode(),env=env).decode().strip()
        text=(ROOT/"hosting"/"Caddyfile").read_text()
        text=text.replace('127.0.0.1:18767',f'127.0.0.1:{mobile}').replace('{$SCOUT_DOMAIN} {','{$SCOUT_DOMAIN} {\n    bind 127.0.0.1\n    tls '+str(cert)+' '+str(key))
        config=root/"Caddyfile"
        config.write_text("{\n admin off\n auto_https disable_redirects\n}\n"+text)
        subprocess.run([caddy,"validate","--config",str(config)],check=True,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        command=[sys.executable,"-B","app.py","serve","--root",str(root/"db"),"--port",str(local),
                 "--mobile-port",str(mobile),"--public-origin",origin]
        def start():return subprocess.Popen(command,env=env,cwd=ROOT,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        panel=start()
        proxy=subprocess.Popen([caddy,"run","--config",str(config)],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        def request(path,body=None,*,auth=True,base=origin,headers=None):
            data=json.dumps(body).encode() if body is not None else None
            h=dict(headers or {})
            if auth:h["Authorization"]="Basic "+base64.b64encode(("test:"+password).encode()).decode()
            if data is not None:h["Content-Type"]="application/json"
            try:
                with urlopen(Request(base+path,data=data,headers=h),context=context,timeout=4) as res:return res.status,res.read()
            except HTTPError as exc:return exc.code,exc.read()

        def ready():
            for _ in range(80):
                try:
                    if request("/api/state?mode=work")[0]==200:return
                except (OSError,URLError):pass
                time.sleep(.1)
            raise AssertionError("Mobile panel did not start")
        try:
            ready()
            assert request("/",auth=False)[0]==401
            state=json.loads(request("/api/state?mode=work")[1])
            assert state["remote"] and "config" not in state and "paths" not in state
            for path in ["/bridge/catalog","/market-import.html","/api/state?mode=demo"]:
                assert request(path)[0]==404
            action=lambda name,data={}:dict(mode="work",action=name,data=data)
            assert request("/api/action",action("pair"),headers={"Origin":origin})[0]==403
            assert request("/api/action",action("villa",{"title":"Ignored"}),headers={"Origin":"https://other.example"})[0]==403
            assert request("/api/action",action("start-run"),headers={"Origin":origin})[0]==200
            created=request("/api/action",action("villa",{"title":"Mobile test villa"}),headers={"Origin":origin})
            assert created[0]==200,created
            local_url=f"http://127.0.0.1:{local}"
            vid=json.loads(request("/api/state",auth=False,base=local_url)[1])["villas"][0]["id"]
            assert request("/api/action",action("favorite",{"villa":vid,"selected":True}),headers={"Origin":origin})[0]==200
            assert json.loads(request("/api/state",auth=False,base=local_url)[1])["villas"][0]["favorite"]
            assert request("/",auth=False,base=f"http://127.0.0.1:{mobile}",headers={"Host":f"127.0.0.1:{https}"})[0]==403
            if os.environ.get("SCOUT_BROWSER_TEST")=="1":
                cert_pub=subprocess.check_output(["openssl","x509","-pubkey","-noout","-in",str(cert)])
                der=subprocess.check_output(["openssl","pkey","-pubin","-outform","der"],input=cert_pub)
                import hashlib
                fingerprint=base64.b64encode(hashlib.sha256(der).digest()).decode()
                subprocess.run(["node","tests/mobile_browser.cjs"],cwd=ROOT,env=dict(env,SCOUT_TEST_URL=origin,
                    SCOUT_TEST_PASSWORD=password,SCOUT_TEST_CERT=fingerprint),check=True)
                assert not json.loads(request("/api/state",auth=False,base=local_url)[1])["villas"][0]["favorite"]
            panel.terminate();panel.wait(timeout=5)
            code,body=request("/")
            assert code==503 and "Нет связи с Mac".encode() in body
            panel=start();ready()
            assert bool(json.loads(request("/api/state")[1])["villas"][0]["favorite"])==(os.environ.get("SCOUT_BROWSER_TEST")!="1")
            print("PASS: authenticated HTTPS, same SQLite state, action restrictions, offline response and recovery")
        finally:
            for proc in (proxy,panel):
                if proc.poll() is None:proc.terminate();proc.wait(timeout=5)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("caddy",help="Path to a Caddy 2.8+ executable")
    main(parser.parse_args().caddy)
