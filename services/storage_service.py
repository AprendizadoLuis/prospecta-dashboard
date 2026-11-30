"""
Supabase Storage pela API REST, com a service role (só no servidor).

O mesmo storage das fotos de clientes e usuários (app.py). Aqui ficam
as operações que os anexos de tickets precisam: enviar, gerar um link
temporário (bucket privado) e apagar.
"""

import os
from urllib.parse import quote

import requests

TIMEOUT = 30


class StorageError(RuntimeError):
    pass


def _config():
    url = os.getenv("SUPABASE_URL", "").rstrip("/")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")

    if not url or not key:
        raise StorageError(
            "SUPABASE_URL ou SUPABASE_SERVICE_ROLE_KEY não configurado."
        )

    return url, {"apikey": key, "Authorization": f"Bearer {key}"}


def _object_url(base, bucket, path):
    return f"{base}/storage/v1/object/{bucket}/{quote(path)}"


def upload_object(bucket, path, data, content_type):
    base, headers = _config()

    response = requests.post(
        _object_url(base, bucket, path),
        headers={**headers, "Content-Type": content_type, "x-upsert": "false"},
        data=data,
        timeout=TIMEOUT,
    )

    if response.status_code not in (200, 201):
        raise StorageError(
            f"upload {response.status_code}: {response.text[:300]}"
        )


def signed_url(bucket, path, expires_in=600):
    """Link temporário para um arquivo de bucket privado."""
    base, headers = _config()

    response = requests.post(
        f"{base}/storage/v1/object/sign/{bucket}/{quote(path)}",
        headers=headers,
        json={"expiresIn": expires_in},
        timeout=TIMEOUT,
    )

    if response.status_code != 200:
        raise StorageError(
            f"sign {response.status_code}: {response.text[:300]}"
        )

    signed = response.json().get("signedURL") or response.json().get("signedUrl")

    if not signed:
        raise StorageError("sign: resposta sem signedURL")

    return f"{base}/storage/v1{signed}"


def delete_objects(bucket, paths):
    """Apaga vários arquivos. Não levanta erro: limpeza é melhor esforço."""
    paths = [path for path in paths if path]

    if not paths:
        return

    try:
        base, headers = _config()
        response = requests.delete(
            f"{base}/storage/v1/object/{bucket}",
            headers=headers,
            json={"prefixes": paths},
            timeout=TIMEOUT,
        )

        if response.status_code not in (200, 204):
            print(
                "ERRO AO APAGAR DO STORAGE: "
                f"{response.status_code} {response.text[:300]}"
            )
    except Exception as exc:
        print(f"ERRO AO APAGAR DO STORAGE: {exc}")
