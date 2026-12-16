# Uso do certificado A1 instalado no Windows (repositório Pessoal do usuário: Cert:\CurrentUser\My).
# Chamado pelo servidor local do Contábil Inteligente. A chave privada nunca sai do repositório do Windows:
# a assinatura (XMLDSig) e as conexões TLS (eSocial, NFS-e nacional) são feitas pelo próprio .NET do Windows.
# Entrada e saída em arquivos JSON temporários (nada de senhas ou chaves em linha de comando ou logs).
param(
  [Parameter(Mandatory=$true)][ValidateSet('listar','assinar','enviar','obter')][string]$Acao,
  [Parameter(Mandatory=$true)][string]$Entrada,
  [Parameter(Mandatory=$true)][string]$Saida
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Security

function Gravar($obj) {
  $json = $obj | ConvertTo-Json -Depth 6 -Compress
  [System.IO.File]::WriteAllText($Saida, $json, (New-Object System.Text.UTF8Encoding($false)))
}

function Certificado($impressao) {
  $c = Get-ChildItem -Path Cert:\CurrentUser\My | Where-Object { $_.Thumbprint -eq $impressao } | Select-Object -First 1
  if (-not $c) { throw "Certificado não encontrado no Windows (repositório Pessoal). Ele foi removido ou está em outro usuário." }
  if (-not $c.HasPrivateKey) { throw "O certificado instalado não tem a chave privada neste computador." }
  return $c
}

try {
  $in = Get-Content -Raw -Encoding UTF8 -Path $Entrada | ConvertFrom-Json
  if ($Acao -eq 'listar') {
    $lista = @()
    foreach ($c in Get-ChildItem -Path Cert:\CurrentUser\My) {
      $exportavel = $null
      try {
        $k = [System.Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPrivateKey($c)
        if ($k -is [System.Security.Cryptography.RSACng]) { $exportavel = [bool]($k.Key.ExportPolicy -band 1) }
      } catch { }
      $lista += @{ der = [Convert]::ToBase64String($c.RawData); temChave = $c.HasPrivateKey; exportavel = $exportavel }
    }
    Gravar @{ ok = $true; certificados = $lista }
  }
  elseif ($Acao -eq 'assinar') {
    $c = Certificado $in.impressao
    $doc = New-Object System.Xml.XmlDocument
    $doc.PreserveWhitespace = $true
    $doc.LoadXml($in.xml)
    $chave = [System.Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPrivateKey($c)
    $sx = New-Object System.Security.Cryptography.Xml.SignedXml($doc)
    $sx.SigningKey = $chave
    $sx.SignedInfo.CanonicalizationMethod = 'http://www.w3.org/TR/2001/REC-xml-c14n-20010315'
    # NF-e (eventos como a manifestação do destinatário): RSA-SHA1, exigido pelos esquemas da NF-e. Demais: RSA-SHA256.
    $sha1 = ($in.algoritmo -eq 'sha1')
    if ($sha1) { $sx.SignedInfo.SignatureMethod = 'http://www.w3.org/2000/09/xmldsig#rsa-sha1' }
    else { $sx.SignedInfo.SignatureMethod = 'http://www.w3.org/2001/04/xmldsig-more#rsa-sha256' }
    # Sem referência: documento todo (eSocial). Com referência: o elemento com esse Id (DPS e eventos da NFS-e nacional).
    $uri = ''
    if ($in.referencia) { $uri = '#' + $in.referencia }
    $ref = New-Object System.Security.Cryptography.Xml.Reference($uri)
    $ref.AddTransform((New-Object System.Security.Cryptography.Xml.XmlDsigEnvelopedSignatureTransform))
    $ref.AddTransform((New-Object System.Security.Cryptography.Xml.XmlDsigC14NTransform))
    if ($sha1) { $ref.DigestMethod = 'http://www.w3.org/2000/09/xmldsig#sha1' }
    else { $ref.DigestMethod = 'http://www.w3.org/2001/04/xmlenc#sha256' }
    $sx.AddReference($ref)
    $ki = New-Object System.Security.Cryptography.Xml.KeyInfo
    $ki.AddClause((New-Object System.Security.Cryptography.Xml.KeyInfoX509Data($c)))
    $sx.KeyInfo = $ki
    $sx.ComputeSignature()
    [void]$doc.DocumentElement.AppendChild($doc.ImportNode($sx.GetXml(), $true))
    Gravar @{ ok = $true; xml = $doc.OuterXml }
  }
  elseif ($Acao -eq 'enviar') {
    $c = Certificado $in.impressao
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $req = [System.Net.HttpWebRequest]::Create($in.url)
    $req.Method = 'POST'
    if ($in.contentType) { $req.ContentType = $in.contentType } else { $req.ContentType = 'text/xml;charset=UTF-8' }
    if ($in.soapAction) { $req.Headers.Add('SOAPAction', $in.soapAction) }
    $req.Accept = '*/*'
    $req.AutomaticDecompression = [System.Net.DecompressionMethods]::GZip -bor [System.Net.DecompressionMethods]::Deflate
    $req.Timeout = [int]$in.timeoutMs
    [void]$req.ClientCertificates.Add($c)
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($in.corpo)
    $req.ContentLength = $bytes.Length
    $s = $req.GetRequestStream(); $s.Write($bytes, 0, $bytes.Length); $s.Close()
    try { $resp = $req.GetResponse() } catch [System.Net.WebException] {
      if ($_.Exception.Response) { $resp = $_.Exception.Response } else { throw "Falha de conexão com o servidor: $($_.Exception.Message)" }
    }
    $leitor = New-Object System.IO.StreamReader($resp.GetResponseStream(), [System.Text.Encoding]::UTF8)
    $corpo = $leitor.ReadToEnd(); $leitor.Close()
    Gravar @{ ok = $true; status = [int]$resp.StatusCode; corpo = $corpo }
  }
  elseif ($Acao -eq 'obter') {
    $c = Certificado $in.impressao
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $req = [System.Net.HttpWebRequest]::Create($in.url)
    $req.Method = 'GET'
    if ($in.accept) { $req.Accept = $in.accept } else { $req.Accept = 'application/json' }
    $req.Timeout = [int]$in.timeoutMs
    $req.AutomaticDecompression = [System.Net.DecompressionMethods]::GZip -bor [System.Net.DecompressionMethods]::Deflate
    [void]$req.ClientCertificates.Add($c)
    try { $resp = $req.GetResponse() } catch [System.Net.WebException] {
      if ($_.Exception.Response) { $resp = $_.Exception.Response } else { throw "Falha de conexão com o servidor: $($_.Exception.Message)" }
    }
    if ($in.binario) {
      # Arquivo (PDF do DANFSe): bytes em Base64, sem passar por texto
      $status = [int]$resp.StatusCode; $tipo = [string]$resp.ContentType
      $mem = New-Object System.IO.MemoryStream
      $resp.GetResponseStream().CopyTo($mem); $resp.Close()
      Gravar @{ ok = $true; status = $status; tipo = $tipo; corpoB64 = [Convert]::ToBase64String($mem.ToArray()) }
    } else {
      $leitor = New-Object System.IO.StreamReader($resp.GetResponseStream(), [System.Text.Encoding]::UTF8)
      $corpo = $leitor.ReadToEnd(); $leitor.Close()
      Gravar @{ ok = $true; status = [int]$resp.StatusCode; corpo = $corpo }
    }
  }
} catch {
  Gravar @{ ok = $false; erro = $_.Exception.Message }
}
