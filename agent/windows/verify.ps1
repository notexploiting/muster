# Verify with the RSA certificate pinned by the installer. Read the message from files.
param([string]$Folder)
$ErrorActionPreference = 'Stop'
$cert = [System.Security.Cryptography.X509Certificates.X509Certificate2]::new((Join-Path $Folder 'cert.der'))
$rsa = [System.Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPublicKey($cert)
$ok = $rsa.VerifyData([IO.File]::ReadAllBytes((Join-Path $Folder 'payload')),
                      [IO.File]::ReadAllBytes((Join-Path $Folder 'signature')),
                      [Security.Cryptography.HashAlgorithmName]::SHA256,
                      [Security.Cryptography.RSASignaturePadding]::Pkcs1)
if (-not $ok) { exit 1 }
Write-Output 'verified'
