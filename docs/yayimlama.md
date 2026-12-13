# WiFiPilot güncellemesi yayımlama

WiFiPilot, [resmî depodaki sürüm listesini](https://github.com/Ahmethan-5032/WiFiPilot/releases) kontrol eder. GitHub'ın [Releases API'sinden](https://docs.github.com/en/rest/releases/releases#list-releases) gelen son 100 yayındaki en yüksek uyumlu sürümü seçer. Taslaklar ve eski sürümler atlanır. Kararlı sürüme geçen kullanıcıya ön sürüm önerilmez.

## Sürümü hazırlama

1. `auto_update.py` içindeki `VERSION` değerini, `version_info.txt` içindeki sayısal ve metin sürüm bilgilerini, `wifipilot.py` ve `release_check.py` sürüm etiketlerini birlikte güncelleyin. Ön sürümlerde `3.2.2-preview`, kararlı sürümlerde `4.1.0` gibi bir değer kullanın.
2. Windows x64 üzerinde `python build_windows.py --build-only` komutunu çalıştırın. Çıktı `dist\WiFiPilot.exe` dosyasıdır.
3. EXE'yi WiFiPilot yayıncı sertifikasıyla Authenticode biçiminde imzalayın. Çıktının adını `WiFiPilot-v<sürüm>-Windows-x64.exe` olarak değiştirin. Dosya adı ve GitHub etiketi, EXE ürün sürümüyle eşleşmelidir.
4. İmzalı dosya için depo kökünden PowerShell ile aşağıdaki betiği çalıştırın. Örnek komutta yayımlayacağınız sürümü kullanın.

```powershell
.\Sign-Update.ps1 -Executable .\dist\WiFiPilot-v3.2.2-preview-Windows-x64.exe
```

Betik Windows kullanıcı sertifika deposundaki WiFiPilot anahtarıyla sürümü, dosya boyutunu ve SHA-256 özetini imzalar. EXE'nin yanında `WiFiPilot-update.json` oluşturur. EXE'yi daha sonra değiştirirseniz imza ve özetleri yeniden oluşturun. Özel anahtarı veya sertifika parolasını depoya eklemeyin.

## GitHub yayını

- GitHub'da sürüm için bir taslak açın. Git etiketini `v3.2.2-preview` örneğindeki gibi belirleyin. Ön sürümlerde **Pre-release** kutusunu işaretleyin.
- Uygulama içinden kurulum için EXE ile `WiFiPilot-update.json` dosyalarını aynı yayına yükleyin. Kullanıcıların elle indirmesi için ZIP ve `SHA256SUMS.txt` de ekleyebilirsiniz.
- Etiketin test edilen commit'i gösterdiğini ve indirme dosyalarının özetlerini doğrulayıp yayımlayın. Önceki istemciden kontrol, indirme, doğrulama ve ayrılmış bir test klasöründe kurulum adımlarını deneyin.

## İmza ve uyumluluk

İstemci güncelleme imzasını Windows [CNG](https://learn.microsoft.com/en-us/windows/win32/api/bcrypt/nf-bcrypt-bcryptverifysignature) ile doğrular. Geçerli açık anahtar `auto_update.py` içinde sabittir. Windows'un yayıncı sertifikasına güvenmesi ayrı bir kontroldür. Bu ön sürümün Authenticode sertifikası kendinden imzalıdır.

Anahtar değişecekse eski anahtara hâlâ erişilebiliyorken yeni açık anahtarı tanıyan bir geçiş sürümünü eski anahtarla imzalayıp yayımlayın. Eski anahtar kaybolursa mevcut istemciler yeni anahtarla imzalanan güncellemeleri otomatik kuramaz. Kullanıcıların yeni bir sürümü elle yüklemesi gerekir.

İmzalı belge yoksa istemci sürüm notlarını açmayı önerir. İmza veya dosya özeti uyuşmazsa kurulum durur. Yeni program, [PyInstaller'ın bağımsız işlem seçeneğini](https://pyinstaller.org/en/stable/common-issues-and-pitfalls.html#using-sys-executable-to-spawn-subprocesses) kullanarak açılır.
