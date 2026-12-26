#!/usr/bin/env python3
"""Valida convites e prepara somente os arquivos públicos para publicação."""
import argparse
import html
import json
from datetime import datetime
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit, unquote

DOMAIN = "greicydesigner.com.br"
ROOT_FILES = {"index.html", "404.html", "_redirects", "_headers"}
INTERNAL = {".git", ".github", "scripts", "tests", "README.md", ".gitignore", ".gitattributes"}


MAX_FILE = 25 * 1024 * 1024
PREVIEW_NAMES = [stem+ext for stem in ("preview","previa","prévia") for ext in (".jpg",".jpeg",".png",".webp")]

class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.references = []
        self.meta = {}
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        for key in ("src", "poster"):
            if a.get(key):
                self.references.append(a[key])
        if tag == "link" and a.get("href") and (a.get("rel") or "").lower() in ("stylesheet", "icon", "apple-touch-icon", "preload", "manifest"):
            self.references.append(a["href"])
        if tag == "meta":
            kind = a.get("property") or a.get("name")
            if kind and a.get("content"):
                self.meta[kind.lower()] = a["content"]
    handle_startendtag = handle_starttag

def local_target(root, page, reference):
    """Return local path; external resources and embedded data aren't fetched."""
    try:
        u = urlsplit(reference.strip())
    except ValueError:
        return None
    if u.scheme and u.scheme not in ("http", "https"):
        return None
    if u.netloc and u.hostname != DOMAIN:
        return None
    if not u.path:
        return None
    path = unquote(u.path)
    target = (root / path.lstrip("/")) if path.startswith("/") else page.parent / path
    target = target.resolve()
    if not target.is_relative_to(root.resolve()):
        raise ValueError("caminho fora da pasta pública")
    if target.is_dir():
        target = target / "index.html"
    if not target.suffix and not target.exists() and target.with_suffix(".html").is_file():
        target = target.with_suffix(".html")
    return target

def set_meta(text,key,value):
    patt=re.compile(r"<meta\b[^>]*>",re.I)
    changed=False
    def replace(m):
        nonlocal changed
        tag=m.group()
        pp=Page();pp.feed(tag)
        if key not in pp.meta:
            return tag
        changed=True
        return re.sub(r"\bcontent\s*=\s*([\"']).*?\1",lambda _: 'content="'+html.escape(value,quote=True)+'"',tag,flags=re.I|re.S,count=1)
    text=patt.sub(replace,text)
    if not changed:
        # Compartilhadores não executam JavaScript: as tags são geradas no HTML publicado.
        text,n=re.subn(r"</head\s*>",lambda _: '<meta property="'+key+'" content="'+html.escape(value,quote=True)+'">\n</head>',text,flags=re.I,count=1)
        if not n:raise ValueError("HTML sem fechamento de head")
    return text

def optimize(folder):
    """Somente padrão novo; não altera convites existentes nem imagens OG personalizadas."""
    index=folder/"index.html"
    source=index.read_text(encoding="utf-8-sig")
    parser=Page()
    parser.feed(source)
    ref=parser.meta.get("og:image","")
    matches=sorted(p for p in folder.rglob("*") if p.is_file() and not p.is_symlink() and p.name.lower() in PREVIEW_NAMES)
    if ref:
        u=urlsplit(ref)
        ref_name=Path(unquote(u.path)).name.lower()
        placeholder=bool(u.hostname and u.hostname.lower()=="seu-site.netlify.app")
        if u.netloc and u.hostname!=DOMAIN and not placeholder:
            return
        if ref_name not in PREVIEW_NAMES:
            return
        if not placeholder:
            target=local_target(folder.parent,index,ref)
            exact=[p for p in matches if p.resolve()==target]
            if exact:
                matches=exact
            else:
                named=[p for p in matches if p.name.lower()==ref_name]
                if named:
                    matches=named
        else:
            named=[p for p in matches if p.name.lower()==ref_name]
            if named:
                matches=named
    if len(matches)!=1:
        print("AVISO: prévia padrão única não encontrada em",folder.name)
        return
    from PIL import Image, ImageOps
    from io import BytesIO
    p=matches[0]
    dest=p.with_name("preview-otimizada.jpg")
    if dest.exists():
        print("AVISO: nome reservado já existente em",folder.name)
        return
    with Image.open(p) as im:
        im=ImageOps.exif_transpose(im).convert("RGBA")
        bg=Image.new("RGB",im.size,"white")
        bg.paste(im,mask=im.getchannel("A"))
        bg.thumbnail((1200,1200))
        for quality in [90,84,78,72,66,60]:
            buf=BytesIO()
            bg.save(buf,format="JPEG",quality=quality,optimize=True,progressive=True)
            if buf.tell()<=550*1024:
                break
        while buf.tell()>550*1024 and min(bg.size)>300:
            bg.thumbnail((max(1,int(bg.width*.85)),max(1,int(bg.height*.85))))
            buf=BytesIO()
            bg.save(buf,format="JPEG",quality=60,optimize=True,progressive=True)
        if buf.tell()>550*1024:
            raise ValueError("Não foi possível otimizar a prévia de "+folder.name)
        dest.write_bytes(buf.getvalue())
    rel=dest.relative_to(folder.parent).as_posix()
    from urllib.parse import quote
    url="https://"+DOMAIN+"/"+quote(rel,safe="/")
    def set_og(text,key,value):
        patt=re.compile(r"<meta\b[^>]*>",re.I)
        changed=False
        def replace(m):
            nonlocal changed
            tag=m.group()
            pp=Page();pp.feed(tag)
            if key not in pp.meta:
                return tag
            changed=True
            return re.sub(r"\bcontent\s*=\s*([\"']).*?\1",lambda _: 'content="'+html.escape(value,quote=True)+'"',tag,flags=re.I|re.S,count=1)
        text=patt.sub(replace,text)
        if not changed:
            text,n=re.subn(r"</head\s*>",lambda _: '<meta property="'+key+'" content="'+html.escape(value,quote=True)+'">\n</head>',text,flags=re.I,count=1)
            if not n:raise ValueError("HTML sem fechamento de head")
        return text
    source=set_og(source,"og:image",url)
    source=set_meta(source,"og:url","https://"+DOMAIN+"/"+folder.name+"/")
    if "og:image:secure_url" in parser.meta:
        source=set_og(source,"og:image:secure_url",url)
    source=set_meta(source,"og:image:width",str(bg.width))
    source=set_meta(source,"og:image:height",str(bg.height))
    source=set_meta(source,"og:image:type","image/jpeg")
    index.write_text(source,encoding="utf-8")
    print("Prévia otimizada:",folder.name)


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("--output",type=Path,required=True)
    root=ap.parse_args().output.resolve()
    for folder in sorted(root.iterdir()):
        if folder.is_dir() and (folder/"index.html").is_file():
            try:
                optimize(folder)
            except (OSError,ValueError) as exc:
                print("AVISO: prévia original preservada em",folder.name,":",exc)
