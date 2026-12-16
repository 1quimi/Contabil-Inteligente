"""Certificados digitais A1: leitura, guarda criptografada, assinatura XMLDSig e conexão TLS mútua.

Duas origens:
- PFX: o arquivo .pfx/.p12 enviado pelo usuário fica criptografado no banco (Fernet), junto com a senha. A chave
  privada só é aberta na memória do servidor local no momento de assinar ou transmitir.
- WINDOWS: certificado já instalado no Windows do usuário (repositório "Pessoal" - CurrentUser\\My, o mesmo usado
  pelo Chrome e pelo Edge). O sistema guarda apenas a impressão digital; assinatura e transmissão são feitas pelo
  próprio Windows (.NET via PowerShell), então a chave privada nunca sai do repositório do Windows.

Em nenhum caso a senha, o arquivo ou a chave vão para o navegador ou para logs.
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import shutil
import ssl
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Certificate, CertificateUse, CertSource, Company, User
from app.services.common import DomainError

PS_SCRIPT = Path(__file__).resolve().parent.parent / "esocial" / "certificado_windows.ps1"
OID_CPF = "2.16.76.1.3.1"  # ICP-Brasil: dados do titular PF (nascimento + CPF...)
OID_CNPJ = "2.16.76.1.3.3"  # ICP-Brasil: CNPJ da PJ
C14N = "http://www.w3.org/TR/2001/REC-xml-c14n-20010315"


# ------------------------------------------------------------------ leitura

def _other_names(cert: x509.Certificate) -> dict[str, bytes]:
    out = {}
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return out
    for n in san:
        if isinstance(n, x509.OtherName):
            v = n.value
            # valor DER: OCTET STRING/UTF8/PrintableString; pega só os bytes de conteúdo
            if len(v) > 2 and v[1] < 0x80:
                v = v[2:]
            out[n.type_id.dotted_string] = v
    return out


def holder_doc(cert: x509.Certificate) -> str | None:
    """CNPJ (e-CNPJ) ou CPF (e-CPF) do titular, pelos campos ICP-Brasil; na falta, pelo nome comum (NOME:DOC)."""
    on = _other_names(cert)
    if OID_CNPJ in on:
        d = re.sub(r"[^0-9A-Za-z]", "", on[OID_CNPJ].decode("latin-1"))
        if len(d) >= 14:
            return d[:14].upper()
    if OID_CPF in on:
        d = re.sub(r"\D", "", on[OID_CPF].decode("latin-1"))
        if len(d) >= 19:
            return d[8:19]
    cn = _cn(cert)
    m = re.search(r":(\d{14}|\d{11})$", cn)
    return m.group(1) if m else None


def _cn(cert: x509.Certificate) -> str:
    attrs = cert.subject.get_attributes_for_oid(x509.NameOID.COMMON_NAME)
    return attrs[0].value if attrs else cert.subject.rfc4514_string()


def describe(cert: x509.Certificate) -> dict:
    cn = _cn(cert)
    return {
        "subject": cert.subject.rfc4514_string()[:500], "holder_name": cn.split(":")[0][:200], "holder_doc": holder_doc(cert),
        "issuer": cert.issuer.rfc4514_string()[:500], "serial": format(cert.serial_number, "x")[:80],
        "thumbprint": cert.fingerprint(hashes.SHA1()).hex().upper(),
        "not_before": cert.not_valid_before_utc, "not_after": cert.not_valid_after_utc,
    }


def load_pfx(data: bytes, password: str):
    try:
        key, cert, chain = pkcs12.load_key_and_certificates(data, password.encode() if password else None)
    except ValueError:
        raise DomainError("Não foi possível abrir o certificado: arquivo inválido ou senha incorreta.")
    if key is None or cert is None:
        raise DomainError("O arquivo não contém a chave privada do certificado (exporte o .pfx com a chave).")
    if not isinstance(key, rsa.RSAPrivateKey):
        raise DomainError("O eSocial exige certificado com chave RSA.")
    return key, cert, chain or []


def validity(c: Certificate, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    days = (c.not_after - now).days
    if now < c.not_before:
        state, tone = "ainda não válido", "red"
    elif days < 0:
        state, tone = "vencido", "red"
    elif days <= 7:
        state, tone = f"vence em {days} dia(s)", "red"
    elif days <= 15:
        state, tone = f"vence em {days} dias", "amber"
    elif days <= 30:
        state, tone = f"vence em {days} dias", "amber"
    else:
        state, tone = "válido", "green"
    return {"dias_restantes": days, "situacao": state, "alerta": tone, "valido": c.not_before <= now <= c.not_after}


def log_use(db: Session, c: Certificate, user: User | None, action: str, detail: str | None = None, *, company_id=None,
            success: bool = True, at=None) -> None:
    use = CertificateUse(certificate_id=c.id, company_id=company_id, user_id=user.id if user else None, action=action,
                         detail=(detail or "")[:300] or None, success=success)
    if at is not None:
        use.created_at = at
    db.add(use)


# ------------------------------------------------------------------ Windows (CurrentUser\My)

def owner_company(db: Session, office_id: int, holder: str | None, requested: Company | None) -> Company | None:
    """Empresa dona do certificado: a do CNPJ do titular, se for uma empresa do escritório (mesmo CNPJ ou, na falta, mesma
    raiz); senão a escolhida na tela. Evita que o e-CNPJ de uma empresa fique preso à que estava selecionada ao cadastrar."""
    if not holder or len(holder) != 14:
        return requested
    comps = list(db.scalars(select(Company).where(Company.office_id == office_id, Company.cnpj.like(holder[:8] + "%"))))
    exact = next((c for c in comps if c.cnpj == holder), None)
    if exact:
        return exact
    if requested is not None and requested.cnpj[:8] == holder[:8]:
        return requested
    return comps[0] if len(comps) == 1 else requested


def usable_by(c: Certificate | None, company: Company) -> bool:
    """O certificado pode assinar/consultar por esta empresa: do escritório (procurador), da própria empresa ou um e-CNPJ
    com a mesma raiz de CNPJ dela."""
    if c is None or c.office_id != company.office_id or not c.active:
        return False
    return c.company_id in (None, company.id) or bool(c.holder_doc and len(c.holder_doc) == 14
                                                     and c.holder_doc[:8] == company.cnpj[:8])


def usable_list(db: Session, company: Company) -> list[Certificate]:
    rows = db.scalars(select(Certificate).where(Certificate.office_id == company.office_id, Certificate.active.is_(True))
                      .order_by(Certificate.not_after.desc()))
    return [c for c in rows if usable_by(c, company)]


def own_certificate(db: Session, company: Company) -> Certificate | None:
    """e-CNPJ válido da própria empresa (mesma raiz de CNPJ), usado quando nenhum foi escolhido."""
    now = datetime.now(timezone.utc)
    for c in usable_list(db, company):
        if c.holder_doc and len(c.holder_doc) == 14 and c.holder_doc[:8] == company.cnpj[:8] and c.not_after > now:
            return c
    return None


def windows_available() -> bool:
    return os.name == "nt" and shutil.which("powershell") is not None


def _powershell(action: str, payload: dict, timeout: int = 180) -> dict:
    if not windows_available():
        raise DomainError("Certificados instalados no Windows só podem ser usados com o sistema rodando no Windows "
                          "(atalho Abrir Contabil). Use o envio do arquivo .pfx neste computador.")
    with tempfile.TemporaryDirectory(prefix="ci-cert-") as tmp:
        inp, out = Path(tmp) / "in.json", Path(tmp) / "out.json"
        inp.write_text(json.dumps(payload), encoding="utf-8")
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(PS_SCRIPT),
                 "-Acao", action, "-Entrada", str(inp), "-Saida", str(out)],
                capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise DomainError("O Windows não respondeu a tempo ao usar o certificado.")
        if not out.exists():
            raise DomainError("Falha ao usar o certificado do Windows: " + (proc.stderr or proc.stdout or "sem resposta").strip()[:300])
        res = json.loads(out.read_text(encoding="utf-8-sig"))
    if not res.get("ok"):
        raise DomainError(res.get("erro") or "Falha ao usar o certificado do Windows.")
    return res


def list_windows_certificates() -> list[dict]:
    res = _powershell("listar", {})
    out = []
    for item in res.get("certificados", []):
        try:
            cert = x509.load_der_x509_certificate(base64.b64decode(item["der"]))
        except Exception:
            continue
        d = describe(cert)
        d.update({"tem_chave": bool(item.get("temChave")), "exportavel": item.get("exportavel")})
        out.append(d)
    return out


# ------------------------------------------------------------------ assinatura e transmissão

@dataclass
class HttpResult:
    status: int
    body: str


@dataclass
class BinaryResult:
    status: int
    content: bytes
    content_type: str


class Signer:
    """Interface comum: assina XML de evento e faz POST com TLS mútuo."""

    certificate: Certificate

    def sign(self, xml: bytes, ref_id: str | None = None) -> bytes:  # pragma: no cover - interface
        """XMLDSig envelopada. Sem ref_id assina o documento todo (URI=""), como o eSocial; com ref_id assina o elemento
        com esse Id (URI="#Id"), como a DPS e o pedido de evento da NFS-e nacional. A assinatura fica no elemento raiz."""
        raise NotImplementedError

    def sign_sha1(self, xml: bytes, ref_id: str) -> bytes:  # pragma: no cover - interface
        """XMLDSig envelopada com RSA-SHA1 e C14N, a exigida pelos esquemas da NF-e (eventos como a manifestação do
        destinatário). Assina o elemento com esse Id; a assinatura fica no elemento raiz."""
        raise NotImplementedError

    def post(self, url: str, body: bytes, headers: dict, ca_bundle: str | None, timeout: int = 120) -> HttpResult:  # pragma: no cover
        raise NotImplementedError

    def get(self, url: str, ca_bundle: str | None, timeout: int = 120) -> HttpResult:  # pragma: no cover
        """GET com TLS mútuo (APIs REST, como a distribuição de NFS-e do Ambiente Nacional)."""
        raise NotImplementedError

    def get_binary(self, url: str, ca_bundle: str | None, accept: str = "application/pdf",
                   timeout: int = 120) -> BinaryResult:  # pragma: no cover
        """GET com TLS mútuo que devolve bytes (por exemplo, o PDF do DANFSe)."""
        raise NotImplementedError


class PfxSigner(Signer):
    def __init__(self, certificate: Certificate):
        self.certificate = certificate
        self.key, self.cert, self.chain = load_pfx(base64.b64decode(certificate.pfx), certificate.password or "")

    def sign(self, xml: bytes, ref_id: str | None = None) -> bytes:
        from lxml import etree
        from signxml import XMLSigner, methods, namespaces

        root = etree.fromstring(xml)
        signer = XMLSigner(method=methods.enveloped, signature_algorithm="rsa-sha256", digest_algorithm="sha256",
                           c14n_algorithm=C14N)
        signer.namespaces = {None: namespaces.ds}
        extra = {"reference_uri": f"#{ref_id}", "id_attribute": "Id"} if ref_id else {}
        signed = signer.sign(root, key=self.key, cert=[self.cert], always_add_key_value=False, **extra)
        return etree.tostring(signed, encoding="UTF-8")

    def sign_sha1(self, xml: bytes, ref_id: str) -> bytes:
        # O signxml recusa SHA-1; a NF-e ainda exige RSA-SHA1, então a assinatura é montada aqui (C14N inclusiva).
        import hashlib

        from cryptography.hazmat.primitives.asymmetric import padding
        from lxml import etree

        ds = "http://www.w3.org/2000/09/xmldsig#"
        root = etree.fromstring(xml)
        alvo = root.xpath("//*[@Id=$i]", i=ref_id)
        if not alvo:
            raise DomainError(f"Elemento {ref_id} não encontrado para assinar.")
        digest = base64.b64encode(hashlib.sha1(etree.tostring(alvo[0], method="c14n")).digest()).decode()
        sig = etree.SubElement(root, f"{{{ds}}}Signature", nsmap={None: ds})
        si = etree.SubElement(sig, f"{{{ds}}}SignedInfo")
        etree.SubElement(si, f"{{{ds}}}CanonicalizationMethod", Algorithm=C14N)
        etree.SubElement(si, f"{{{ds}}}SignatureMethod", Algorithm=ds + "rsa-sha1")
        ref = etree.SubElement(si, f"{{{ds}}}Reference", URI=f"#{ref_id}")
        tr = etree.SubElement(ref, f"{{{ds}}}Transforms")
        etree.SubElement(tr, f"{{{ds}}}Transform", Algorithm=ds + "enveloped-signature")
        etree.SubElement(tr, f"{{{ds}}}Transform", Algorithm=C14N)
        etree.SubElement(ref, f"{{{ds}}}DigestMethod", Algorithm=ds + "sha1")
        etree.SubElement(ref, f"{{{ds}}}DigestValue").text = digest
        valor = self.key.sign(etree.tostring(si, method="c14n"), padding.PKCS1v15(), hashes.SHA1())
        etree.SubElement(sig, f"{{{ds}}}SignatureValue").text = base64.b64encode(valor).decode()
        x509data = etree.SubElement(etree.SubElement(sig, f"{{{ds}}}KeyInfo"), f"{{{ds}}}X509Data")
        etree.SubElement(x509data, f"{{{ds}}}X509Certificate").text = base64.b64encode(
            self.cert.public_bytes(serialization.Encoding.DER)).decode()
        return etree.tostring(root, encoding="UTF-8")

    def post(self, url: str, body: bytes, headers: dict, ca_bundle: str | None, timeout: int = 120) -> HttpResult:
        import httpx

        with httpx.Client(verify=self._tls(ca_bundle), timeout=timeout) as client:
            r = client.post(url, content=body, headers=headers)
        return HttpResult(r.status_code, r.text)

    def get(self, url: str, ca_bundle: str | None, timeout: int = 120) -> HttpResult:
        import httpx

        with httpx.Client(verify=self._tls(ca_bundle), timeout=timeout) as client:
            r = client.get(url, headers={"Accept": "application/json"})
        return HttpResult(r.status_code, r.text)

    def get_binary(self, url: str, ca_bundle: str | None, accept: str = "application/pdf", timeout: int = 120) -> BinaryResult:
        import httpx

        with httpx.Client(verify=self._tls(ca_bundle), timeout=timeout) as client:
            r = client.get(url, headers={"Accept": accept})
        return BinaryResult(r.status_code, r.content, r.headers.get("content-type", ""))

    def _tls(self, ca_bundle: str | None) -> ssl.SSLContext:
        ctx = ssl.create_default_context(cafile=ca_bundle) if ca_bundle else ssl.create_default_context()
        if ca_bundle:
            ctx.load_default_certs()
        # A chave vai para um arquivo temporário cifrado com senha aleatória (nunca em claro no disco) e é apagada logo após.
        pw = secrets.token_urlsafe(32).encode()
        with tempfile.TemporaryDirectory(prefix="ci-tls-") as tmp:
            certfile, keyfile = Path(tmp) / "c.pem", Path(tmp) / "k.pem"
            certfile.write_bytes(self.cert.public_bytes(serialization.Encoding.PEM)
                                 + b"".join(c.public_bytes(serialization.Encoding.PEM) for c in self.chain))
            keyfile.write_bytes(self.key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                       serialization.BestAvailableEncryption(pw)))
            ctx.load_cert_chain(str(certfile), str(keyfile), password=pw)
        return ctx


class WindowsSigner(Signer):
    def __init__(self, certificate: Certificate):
        self.certificate = certificate

    def sign(self, xml: bytes, ref_id: str | None = None) -> bytes:
        res = _powershell("assinar", {"impressao": self.certificate.thumbprint, "xml": xml.decode("utf-8"),
                                      "referencia": ref_id or ""})
        return res["xml"].encode("utf-8")

    def sign_sha1(self, xml: bytes, ref_id: str) -> bytes:
        res = _powershell("assinar", {"impressao": self.certificate.thumbprint, "xml": xml.decode("utf-8"),
                                      "referencia": ref_id, "algoritmo": "sha1"})
        return res["xml"].encode("utf-8")

    def post(self, url: str, body: bytes, headers: dict, ca_bundle: str | None, timeout: int = 120) -> HttpResult:
        res = _powershell("enviar", {"impressao": self.certificate.thumbprint, "url": url, "corpo": body.decode("utf-8"),
                                     "soapAction": headers.get("SOAPAction", ""), "contentType": headers.get("Content-Type", ""),
                                     "timeoutMs": timeout * 1000}, timeout + 30)
        return HttpResult(int(res.get("status") or 0), res.get("corpo") or "")

    def get(self, url: str, ca_bundle: str | None, timeout: int = 120) -> HttpResult:
        res = _powershell("obter", {"impressao": self.certificate.thumbprint, "url": url, "timeoutMs": timeout * 1000}, timeout + 30)
        return HttpResult(int(res.get("status") or 0), res.get("corpo") or "")

    def get_binary(self, url: str, ca_bundle: str | None, accept: str = "application/pdf", timeout: int = 120) -> BinaryResult:
        res = _powershell("obter", {"impressao": self.certificate.thumbprint, "url": url, "timeoutMs": timeout * 1000,
                                    "accept": accept, "binario": True}, timeout + 30)
        return BinaryResult(int(res.get("status") or 0), base64.b64decode(res.get("corpoB64") or ""), res.get("tipo") or "")


def signer_for(c: Certificate) -> Signer:
    if not c.active:
        raise DomainError("Certificado desativado.")
    v = validity(c)
    if not v["valido"]:
        raise DomainError(f"Certificado {v['situacao']}. Cadastre um certificado válido.")
    return PfxSigner(c) if c.source == CertSource.PFX else WindowsSigner(c)
