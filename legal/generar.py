#!/usr/bin/env python3
"""Genera las páginas legales de Last-Mile (v3.0) desde legal/<idioma>/*.md.

Uso (desde la raíz del repo; requiere pandoc):  python3 legal/generar.py

- Una página por documento en api/web/legal/, con un <article> por idioma
  (12 idiomas) y selector; recuerda el idioma en localStorage 'lastmile_lang'
  (el mismo que usa js/i18n.js). Árabe con dirección derecha a izquierda.
- Las URLs antiguas (terminos.html, privacidad.html, ...) quedan como
  redirecciones a la página nueva, para no romper enlaces.
"""
import html
import os
import re
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "api", "web")
LANGS = ["es", "en", "pt", "fr", "de", "it", "nl", "ar", "hi", "ja", "ko", "zh"]
NOMBRES = {"es": "Español", "en": "English", "pt": "Português", "fr": "Français", "de": "Deutsch",
           "it": "Italiano", "nl": "Nederlands", "ar": "العربية", "hi": "हिन्दी", "ja": "日本語",
           "ko": "한국어", "zh": "中文"}
VOLVER = {"es": "← Volver", "en": "← Back", "pt": "← Voltar", "fr": "← Retour", "de": "← Zurück",
          "it": "← Indietro", "nl": "← Terug", "ar": "→ رجوع", "hi": "← वापस", "ja": "← 戻る",
          "ko": "← 돌아가기", "zh": "← 返回"}
# documento maestro -> página en api/web/legal/
DOCS = {
    "terminos": "terminos-condiciones",
    "privacidad": "aviso-privacidad",
    "encargo-datos": "encargo-datos",
    "aviso-choferes": "aviso-choferes",
    "aviso-destinatarios": "aviso-destinatarios",
    "sla": "sla",
    "cookies": "politica-cookies",
    "deslinde": "deslinde-responsabilidades",
    "ia": "politica-ia",
    "uso-aceptable": "uso-aceptable",
    "aviso-legal": "aviso-legal",
    "anexo-regional": "anexo-regional",
}
# URL antigua -> página nueva (relativas a api/web/)
REDIRECCIONES = {
    "terminos.html": "legal/terminos-condiciones.html",
    "privacidad.html": "legal/aviso-privacidad.html",
    "privacidad-eeuu.html": "legal/anexo-regional.html",
    "cookies.html": "legal/politica-cookies.html",
    "deslinde.html": "legal/deslinde-responsabilidades.html",
    "sla.html": "legal/sla.html",
    "regulaciones-ia.html": "legal/politica-ia.html",
    "proteccion-datos.html": "legal/encargo-datos.html",
    "legal/politica-cobros-reembolsos.html": "legal/terminos-condiciones.html",
}
LINK = re.compile(r"\]\(([a-z-]+)\.md(#[^)]*)?\)")

CSS = """*{margin:0;padding:0;box-sizing:border-box}
body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Noto Sans',sans-serif;line-height:1.7;color:#1a1a2e;background:#f8f9fa}
header{position:sticky;top:0;background:#fff;border-bottom:1px solid #dee2e6;z-index:5}
.bar{max-width:900px;margin:0 auto;padding:.7rem 2rem;display:flex;justify-content:space-between;align-items:center;gap:1rem}
.bar a{color:#007bff;text-decoration:none;font-weight:500}
#lang-sel{font-size:.9rem;padding:.3rem .5rem;border:1px solid #ced4da;border-radius:6px;background:#fff}
main{max-width:900px;margin:0 auto;padding:2rem}
h1{font-size:1.9rem;color:#0d1b2a;margin-bottom:.5rem}
h2{font-size:1.35rem;color:#16213e;margin:2rem 0 1rem;padding-top:1rem;border-top:1px solid #e9ecef}
h3{font-size:1.1rem;margin:1.5rem 0 .5rem}
p,li{color:#2d3436;margin:.5rem 0}
ul,ol{padding-inline-start:1.5rem;margin:.5rem 0}
table{border-collapse:collapse;width:100%;margin:1rem 0;font-size:.92rem;background:#fff}
th,td{border:1px solid #dee2e6;padding:.5rem;text-align:start;vertical-align:top}
th{background:#f1f3f5}
blockquote{border-inline-start:4px solid #ffc107;background:#fff3cd;padding:.8rem 1rem;margin:1rem 0}
mark{background:#ffe066}
a{color:#007bff}
footer{max-width:900px;margin:0 auto;padding:2rem;color:#6c757d;font-size:.85rem}"""

PLANTILLA = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{titulo} — Last-Mile</title>
<meta name="description" content="{desc}">
<style>
{css}
</style>
</head>
<body>
<header><div class="bar"><a href="/" id="back-link">← Volver</a>
<select id="lang-sel" aria-label="Idioma / Language">{opciones}</select></div></header>
<main>
{articulos}
</main>
<footer>Last-Mile · <a href="/legal/terminos-condiciones.html">Términos</a> · <a href="/legal/aviso-privacidad.html">Privacidad</a> · <a href="/legal/aviso-legal.html">Aviso legal</a> · <a href="/legal/anexo-regional.html">Anexo regional</a></footer>
<script>
(function(){{
  var LANGS={langs};
  var BACK={volver};
  function detect(){{try{{var l=(localStorage.getItem("lastmile_lang")||navigator.language||"es").slice(0,2).toLowerCase();return LANGS.indexOf(l)>=0?l:"es";}}catch(e){{return "es";}}}}
  var sel=document.getElementById("lang-sel"),back=document.getElementById("back-link");
  function show(l){{
    LANGS.forEach(function(x){{var a=document.getElementById("doc-"+x);if(a)a.hidden=(x!==l);}});
    document.documentElement.lang=l;document.documentElement.dir=(l==="ar")?"rtl":"ltr";
    if(sel)sel.value=l;if(back&&BACK[l])back.textContent=BACK[l];
  }}
  if(sel)sel.addEventListener("change",function(){{try{{localStorage.setItem("lastmile_lang",sel.value);}}catch(e){{}}show(sel.value);}});
  show(detect());
}})();
</script>
</body>
</html>
"""

REDIR = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta http-equiv="refresh" content="0; url=/{destino}">
<link rel="canonical" href="/{destino}">
<title>Last-Mile</title>
</head>
<body><p>Este documento se movió: <a href="/{destino}">/{destino}</a></p></body>
</html>
"""


def leer(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def escribir(p, txt):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(txt)


def preparar(md, lang):
    def sub(m):
        doc, anc = m.group(1), m.group(2) or ""
        if doc not in DOCS:
            return m.group(0)
        if anc:
            anc = "#" + lang + "-" + anc[1:]
        return f"](/legal/{DOCS[doc]}.html{anc})"
    md = LINK.sub(sub, md)
    return re.sub(r"\]\(#([^)]+)\)", lambda m: f"](#{lang}-{m.group(1)})", md)


def a_html(md, lang):
    out = subprocess.run(["pandoc", "-f", "gfm", "-t", "html", f"--id-prefix={lang}-"],
                         input=md.encode("utf-8"), capture_output=True, check=True).stdout.decode("utf-8")
    return re.sub(r"\[\[(.+?)\]\]", lambda m: "<mark>[[" + m.group(1) + "]]</mark>", out, flags=re.S)


def titulo(md):
    for line in md.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return "Last-Mile"


def texto_plano(h, n=155):
    t = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h))).strip()
    t = re.sub(r"\[\[.*?\]\]", "", t)
    return (t[: n - 1] + "…") if len(t) > n else t


def main():
    import json
    opciones = "".join(f'<option value="{l}">{NOMBRES[l]}</option>' for l in LANGS)
    for doc, pagina in DOCS.items():
        articulos, tit_es, desc = [], "", ""
        for lang in LANGS:
            md = leer(os.path.join(ROOT, "legal", lang, doc + ".md"))
            cuerpo = a_html(preparar(md, lang), lang)
            if lang == "es":
                tit_es, desc = titulo(md), texto_plano(cuerpo)
            oculto = "" if lang == "es" else " hidden"
            direc = ' dir="rtl"' if lang == "ar" else ""
            articulos.append(f'<article id="doc-{lang}" lang="{lang}"{direc}{oculto}>\n{cuerpo}</article>')
        escribir(os.path.join(WEB, "legal", pagina + ".html"), PLANTILLA.format(
            titulo=html.escape(tit_es), desc=html.escape(desc, quote=True), css=CSS, opciones=opciones,
            articulos="\n".join(articulos), langs=json.dumps(LANGS),
            volver=json.dumps(VOLVER, ensure_ascii=False)))
    for viejo, destino in REDIRECCIONES.items():
        escribir(os.path.join(WEB, viejo), REDIR.format(destino=destino))
    print("ok")


if __name__ == "__main__":
    main()
