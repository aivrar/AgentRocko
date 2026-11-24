from re import fullmatch
from typing import Any
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request

from .application_services import ApplicationServiceContext, ApplicationServiceError
from .provider_credentials import ProviderCredentialAuthority


_CREDENTIAL_REF = "huggingface:models"


def _validate_token(token: str) -> str:
    if not isinstance(token, str) or fullmatch(r"hf_[A-Za-z0-9]{1,509}", token) is None:
        raise ValueError("Invalid Hugging Face token.")
    return token


class HuggingFaceAccess:
    def __init__(self, vault: ProviderCredentialAuthority) -> None:
        self._vault = vault

    def status(self) -> dict[str, Any]:
        entries = self._vault.list(provider="huggingface")
        return {
            "schema_version": 1,
            "configured": any(
                entry["credential_ref"] == _CREDENTIAL_REF for entry in entries
            ),
        }

    def save(self, token: str) -> dict[str, Any]:
        self._vault.save(
            "huggingface",
            "models",
            _validate_token(token),
            base_url="https://huggingface.co",
        )
        return self.status()

    def clear(self) -> dict[str, Any]:
        self._vault.delete(_CREDENTIAL_REF)
        return self.status()

    def token(self) -> str | None:
        token = self._vault.get(_CREDENTIAL_REF)
        if token is None:
            return None
        return _validate_token(token)


def hugging_face_headers(url: str, token: str | None) -> dict[str, str]:
    if token is None:
        return {}
    token = _validate_token(token)
    parsed = urlsplit(url)
    port = parsed.port
    if (
        parsed.scheme == "https"
        and parsed.hostname == "huggingface.co"
        and port in (None, 443)
        and parsed.username is None
        and parsed.password is None
    ):
        return {"Authorization": f"Bearer {token}"}
    return {}


class HuggingFaceRedirectHandler(HTTPRedirectHandler):
    def __init__(self, token: str | None) -> None:
        super().__init__()
        self._token = None if token is None else _validate_token(token)

    def redirect_request(
        self, req: Request, fp: Any, code: int, msg: str,
        headers: Any, newurl: str,
    ) -> Request | None:
        try:
            parsed = urlsplit(newurl)
            if parsed.scheme != "https":
                raise ValueError
            authorization = hugging_face_headers(newurl, self._token)
        except ValueError:
            raise ValueError("Hugging Face redirect is invalid or insecure.") from None
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None:
            for name in tuple(redirected.headers) + tuple(redirected.unredirected_hdrs):
                if name.lower() == "authorization":
                    redirected.remove_header(name)
            for name, value in authorization.items():
                redirected.add_header(name, value)
        return redirected


def require_local_ui(context: ApplicationServiceContext) -> None:
    principal = context.principal
    if not (
        principal.authenticated
        and not principal.remote
        and principal.transport == "http"
        and principal.principal_id.startswith("first-party-ui:")
    ):
        raise ApplicationServiceError(
            code="models.hub.local_ui_required",
            message="Manage the Hugging Face token in the local app.",
            status=403,
        )
