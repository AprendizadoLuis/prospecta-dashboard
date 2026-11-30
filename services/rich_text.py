"""
Descrição das tarefas em rich text (editor Quill) e links clicáveis.

O HTML vindo do navegador nunca é confiável: passa por uma lista do
que é permitido (nh3) ao salvar e de novo ao exibir. Imagens só do
próprio app (/tarefas/imagens/<id>, bucket privado). Links abrem em
outra aba, sem passar a página de origem.

Descrições antigas são texto simples: viram parágrafos, com os links
tornados clicáveis, sem mudar nada no banco.
"""

import html
import re

import nh3
from markupsafe import Markup, escape

ALLOWED_TAGS = {
    "p", "br", "strong", "b", "em", "i", "u", "s", "a",
    "ul", "ol", "li", "h2", "h3", "blockquote", "pre", "code", "img",
}

ALLOWED_ATTRIBUTES = {
    "a": {"href"},
    "img": {"src", "alt"},
    # Quill 2 guarda as listas como <ol><li data-list="bullet|ordered">.
    "li": {"data-list"},
}

IMAGE_PATH = re.compile(r"^/tarefas/imagens/[0-9a-f-]{36}$", re.IGNORECASE)

_HTML_HINT = re.compile(
    r"<(p|br|ul|ol|li|strong|em|u|s|a|h[1-6]|blockquote|pre|img)\b",
    re.IGNORECASE,
)

_URL = re.compile(r"(?i)\b((?:https?://|www\.)[^\s<>\"']+)")

_BLOCK_END = re.compile(r"(?i)</(p|li|h[1-6]|blockquote|pre)>|<br\s*/?>")

MAX_DESCRIPTION_LENGTH = 50000


def looks_like_html(text):
    return bool(text) and bool(_HTML_HINT.search(text))


def _attribute_filter(tag, attribute, value):
    if tag == "img" and attribute == "src":
        return value if IMAGE_PATH.match(value or "") else None

    if tag == "li" and attribute == "data-list":
        return value if value in ("bullet", "ordered") else None

    return value


def sanitize_html(text):
    return nh3.clean(
        text or "",
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        attribute_filter=_attribute_filter,
        url_schemes={"http", "https", "mailto"},
        link_rel="noopener noreferrer",
        set_tag_attribute_values={"a": {"target": "_blank"}},
    )


def plain_text(text):
    """Texto puro (prévia, busca, avisos). Funciona nos dois formatos."""
    if not text:
        return ""

    if looks_like_html(text):
        text = _BLOCK_END.sub(" ", text)
        text = html.unescape(nh3.clean(text, tags=set()))

    return " ".join(text.split())


def clean_description(text):
    """
    Descrição como vai para o banco: HTML limpo (do editor) ou texto
    simples; vazia (inclusive o "<p><br></p>" do editor) vira None.
    """
    text = (text or "").strip()

    if not text:
        return None

    if looks_like_html(text):
        text = sanitize_html(text).strip()

        has_image = "<img" in text
        if not plain_text(text) and not has_image:
            return None

    return text[:MAX_DESCRIPTION_LENGTH] or None


def linkify(text):
    """Texto simples, escapado, com os endereços virando links."""
    escaped = str(escape(text or ""))

    def link(match):
        url = match.group(1)
        trailing = ""

        # Pontuação no fim da frase não faz parte do endereço.
        while url and url[-1] in ".,;:!?)":
            trailing = url[-1] + trailing
            url = url[:-1]

        href = url if url.lower().startswith("http") else "https://" + url

        return (
            f'<a href="{href}" target="_blank" rel="noopener noreferrer">'
            f"{url}</a>{trailing}"
        )

    return Markup(_URL.sub(link, escaped))


def render_description(text):
    """HTML seguro para exibir a descrição."""
    if not text:
        return Markup("")

    if looks_like_html(text):
        return Markup(sanitize_html(text))

    paragraphs = [part for part in re.split(r"\n\s*\n", text.strip()) if part.strip()]

    return Markup("".join(
        "<p>" + str(linkify(part)).replace("\n", "<br>") + "</p>"
        for part in paragraphs
    ))


def editor_html(text):
    """O que o editor carrega: o HTML salvo, ou o texto antigo convertido."""
    return render_description(text)
