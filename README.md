<p align="center"><img src="ui/logo.png" width="38" alt=""></p>
<h1 align="center">WiFiPilot</h1>
<p align="center"><strong>Windows 10 ve 11 · x64 · v3.2.2 Preview</strong></p>
<p align="center">İzinli açık Wi-Fi ağlarını indirme hızı, HTTPS yanıt süresi ve bağlantı kararlılığına göre karşılaştırın.</p>

![WiFiPilot tarama animasyonu. Studio Wi-Fi ve bağlantı bilgileri örnektir.](docs/sinyal.gif)

<p align="center">
  <a href="https://github.com/Ahmethan-5032/WiFiPilot/releases/download/v3.2.2-preview/WiFiPilot-v3.2.2-preview-Windows-x64.zip"><strong>Windows için indir (ZIP)</strong></a> ·
  <a href="https://github.com/Ahmethan-5032/WiFiPilot/releases/download/v3.2.2-preview/WiFiPilot-v3.2.2-preview-Windows-x64.exe">Tek dosya (EXE)</a> ·
  <a href="https://github.com/Ahmethan-5032/WiFiPilot/releases/tag/v3.2.2-preview">Sürüm notları</a> ·
  <a href="https://github.com/Ahmethan-5032/WiFiPilot/releases/download/v3.2.2-preview/SHA256SUMS.txt">SHA-256</a>
</p>

> [!IMPORTANT]
> Bu bir **ön sürüm**. EXE, kendinden imzalı bir test sertifikasıyla imzalandı. Windows yayıncıya varsayılan olarak güvenmez ve uyarı gösterebilir. DigiCert zaman damgası imza zamanını doğrular. Yayıncı kimliğini doğrulamaz.

## Otomatik güncelleme

**v3.2.1 veya daha eski bir sürüm kullanıyorsanız** WiFiPilot'u sistem tepsisinden kapatıp yukarıdaki Windows paketini bir kez elle indirin. ZIP içindeki `WiFiPilot.exe` dosyasını mevcut uygulamanın yerine koyabilirsiniz.

1. WiFiPilot açılışta [GitHub sürümlerini](https://github.com/Ahmethan-5032/WiFiPilot/releases) kontrol eder. Yeni bir sürüm varsa **Sürüm merkezi** açılır. Uygulama tepsideyse bildirim görünür.
2. **İndir ve kur** düğmesiyle sürüm numarasını ve indirme boyutunu inceleyin. Onay verirseniz uygulama imzayı ve EXE'nin SHA-256 değerini doğrular, ardından yeniden başlar.
3. **Tanılama ve araçlar → Sürüm merkezi** bölümünden işlem geçmişini görebilir, açılış kontrolünü kapatabilir veya **Şimdi kontrol et** ile elle sorgulayabilirsiniz.

Güncelleyici yalnızca uygulama dosyasını değiştirir. Ayarlar, onaylı ağlar ve ölçüm veritabanı korunur. Yeni EXE çevrimdışı açılış testini geçemezse önceki dosya geri yüklenir. Kaynak kodundan çalıştırıldığında güncellemeler elle indirilir.

## İlk ölçüm

1. **ZIP paketini** bir klasöre çıkarıp `WiFiPilot.exe` dosyasını açın. Pakette kullanım kılavuzu, imza bilgileri ve test sonuçları da bulunur. Python kurulumu gerekmez.
2. Windows üzerinden kullanma izniniz olan açık bir ağa bağlanın. **Ağlar** sekmesinde ağı seçip **Seçili ağı onayla** düğmesine basın.
3. **Mevcut ağı ölç** düğmesiyle ilk ölçümü başlatın. Sonuçları **Tanılama ve araçlar → Bağlantı performansı** bölümünde inceleyin.

Etkin bir Wi-Fi adaptörü ve Windows `curl.exe` gerekir. Tarama için Windows konum izni gerekebilir. Hız testleri internet kotası kullanır. Birden fazla ağı karşılaştırırken bağlantınız geçici olarak kesilebilir.

## Ölçümleri okuma

| Gösterge | Nasıl yorumlanır? |
| --- | --- |
| Sinyal ve bağlantı hızı | Adaptörün erişim noktasıyla bağlantısını gösterir. İnternetten indirme hızı ayrı ölçülür. |
| HTTPS yanıt süresi | İstekten ilk bayta kadar geçen süredir. Medyan tipik süreyi, en az 20 başarılı yanıttan sonra görünen P95 ise yavaş yanıtları anlamaya yardımcı olur. |
| Gecikme eğilimi | Son üç ölçüm turunu önceki üç turla karşılaştırır. Pozitif fark, yanıtların yavaşladığını gösterir. |
| HTTPS hata oranı | Başarısız HTTPS isteklerinin yüzdesidir. Paket kaybı ayrı bir ölçümdür. |
| Hız değişimi | Son iki geçerli hız testinde ortak olan sunucuların sonuçlarını karşılaştırır. |

Panel aynı ağ ve erişim noktası için son **30 dakikadaki en fazla 60 turu** değerlendirir. Tabloda en yeni altı tur görünür. Yeterli veri yoksa ilgili alanda çizgi görürsünüz. Paneli açmak yeni bir hız testi başlatmaz.

## Arayüz ve kısayollar

Tarama sırasında Wi-Fi simgesi hareket eder. Tarama bitince simge yeniden sinyal düzeyini gösterir. Üst çubuktaki **Animasyon** anahtarıyla geçişleri ve grafik hareketlerini kapatabilirsiniz. Uygulama seçiminizi hatırlar.

| `Ctrl+1` | `Ctrl+2` | `Ctrl+3` |
| --- | --- | --- |
| Ağlar | Tanılama ve araçlar | Olay günlüğü |

[Hareketsiz önizleme](docs/sinyal.png) · [Kullanım kılavuzu](OKU_BENI.txt) · [Sürüm merkezi ve bildirimler](SURUM_MERKEZI.txt)

## Test ve doğrulama

**13 Aralık 2026** tarihinde Windows 11 x64 ve Python 3.12.10 ile [650 testin tamamı geçti](TEST_SONUCLARI.txt). Temiz derleme sırasında testler tekrar çalıştırıldı. Paketlenmiş uygulamanın çevrimdışı açılışı, Tkinter arayüz bileşenleri, Windows kitaplıkları, `curl.exe` ve adaptör algılama kontrol edildi.

Güncelleme testi için ayrı bir klasördeki v3.2.1 EXE kopyası v3.2.2 ile değiştirildi. Test ayarları, onaylı ağlar ve SQLite veritabanı işlemden önce ve sonra bire bir eşleşti.

Windows 10, canlı Wi-Fi taraması, ağ geçişi ve gerçek hız ölçümü bu doğrulamaya dahil edilmedi.

<details>
<summary>İndirilen dosyanın SHA-256 değerini kontrol etme</summary>

İndirdiğiniz dosyanın bulunduğu klasörde PowerShell açın ve ilgili komutu çalıştırın.

```powershell
Get-FileHash .\WiFiPilot-v3.2.2-preview-Windows-x64.zip -Algorithm SHA256
Get-FileHash .\WiFiPilot-v3.2.2-preview-Windows-x64.exe -Algorithm SHA256
```

Çıktıyı [SHA256SUMS.txt](https://github.com/Ahmethan-5032/WiFiPilot/releases/download/v3.2.2-preview/SHA256SUMS.txt) içindeki aynı dosya adıyla karşılaştırın. ZIP içindeki `WiFiPilot.exe` ile tek başına indirilen EXE aynı dosyadır.

</details>

<details>
<summary>Kaynak kodundan çalıştırma ve EXE oluşturma</summary>

[Bu sürümün kaynak kodunu](https://github.com/Ahmethan-5032/WiFiPilot/archive/refs/tags/v3.2.2-preview.zip) çıkarın. Python 3.10 veya üzeri ve Tkinter gerekir. `ui` klasörünü `wifipilot.py` ile aynı dizinde tutun. Ön kontrol için `Sistem-Kontrol.cmd`, uygulamayı açmak için `Baslat.cmd` dosyasını kullanın.

Testleri çalıştırmak ve kurulum yapmadan bir EXE oluşturmak için kaynak klasöründe şu komutları kullanın.

```powershell
python -m unittest discover -v
python build_windows.py --build-only
```

Derleme betiği geçici bir Python ortamında bağımlılıkları indirir, testleri çalıştırır ve `dist\WiFiPilot.exe` dosyasını çevrimdışı denetler. Yerel derleme imzasızdır.

</details>

## Yeni sürüm yayımlayanlar için

Uygulama içinden kurulum için sürüme uygun Windows EXE ile imzalı `WiFiPilot-update.json` dosyasını GitHub Releases'a birlikte ekleyin. [Yayımlama ve imzalama adımları](docs/yayimlama.md).
