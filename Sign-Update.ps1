# Run on the publisher's Windows machine after Authenticode signing.
# Only the signed JSON and already-signed EXE are release assets. No key export.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Executable)
$ErrorActionPreference = 'Stop'
$exe = Get-Item -LiteralPath $Executable
$tag = 'v' + $exe.VersionInfo.ProductVersion
if ($exe.VersionInfo.ProductName -cne 'WiFiPilot' -or
    $tag -cnotmatch '^v[0-9]+\.[0-9]+(\.[0-9]+)?(-preview)?$' -or
    $exe.Name -cne "WiFiPilot-$tag-Windows-x64.exe") {
    throw 'Expected WiFiPilot-v<version>-Windows-x64.exe matching its product version.'
}
$cert = (Get-AuthenticodeSignature -LiteralPath $exe.FullName).SignerCertificate
if (!$cert -or $cert.Thumbprint -ne '410C293487AD398A6E568BC5F9D27BA1C565B26E') {
    throw 'Missing expected WiFiPilot signing certificate.'
}
$signer = Get-Item -LiteralPath "Cert:\CurrentUser\My\$($cert.Thumbprint)"
if (!$signer.HasPrivateKey -or (Get-Date) -gt $signer.NotAfter) {
    throw 'The WiFiPilot signing key is missing or the certificate expired.'
}
$sha = (Get-FileHash -LiteralPath $exe.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
$size = $exe.Length
$payload = [Text.Encoding]::ASCII.GetBytes("WiFiPilot/windows-x64/v1`n$tag`n$size`n$sha`n")
$rsa = [Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPrivateKey($signer)
try {
    $signature = $rsa.SignData($payload, [Security.Cryptography.HashAlgorithmName]::SHA256,
                                [Security.Cryptography.RSASignaturePadding]::Pkcs1)
} finally {
    $rsa.Dispose()
}
$manifest = [ordered]@{
    tag = $tag
    size = $size
    sha256 = $sha
    signature = [Convert]::ToBase64String($signature)
} | ConvertTo-Json -Compress
$output = Join-Path $exe.DirectoryName 'WiFiPilot-update.json'
[IO.File]::WriteAllText($output, $manifest, [Text.UTF8Encoding]::new($false))
Write-Output $output
