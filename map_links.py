"""Expand only Google Maps share links, without cookies or embedded page scripts."""
import urllib.error
import urllib.parse
import urllib.request

SHORT = {"maps.app.goo.gl", "goo.gl"}
GOOGLE = {"www.google.com", "google.com", "maps.google.com", "www.google.co.id", "maps.google.co.id"}


def map_host(url):
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or u.username or u.password or u.port is not None:
        raise ValueError("Нужна ссылка Google Maps")
    if u.hostname == "goo.gl" and not u.path.startswith("/maps/"):
        raise ValueError("Нужна ссылка на карту")
    if u.hostname not in SHORT | GOOGLE:
        raise ValueError("Нужна ссылка Google Maps")
    return u.hostname


class MapRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        map_host(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def expand_pin(url):
    if not isinstance(url,str) or len(url)>3000 or map_host(url) not in SHORT:
        raise ValueError("Нужна короткая ссылка Google Maps")
    opener=urllib.request.build_opener(MapRedirect)
    # Some Maps links accept only GET. Only headers and the final URL are needed.
    with opener.open(urllib.request.Request(url,headers={"User-Agent":"Mozilla/5.0"}),timeout=6) as response:
        result=response.geturl()
        map_host(result)
        return {"url":result}
