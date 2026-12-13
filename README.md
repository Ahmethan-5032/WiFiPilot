# WiFiPilot 3.2.1 Preview

Windows 10 ve 11 için Wi-Fi ölçüm ve karşılaştırma aracı. Onayladığınız açık ağların hızını, HTTPS yanıt süresini ve bağlantı kararlılığını karşılaştırır.

![WiFiPilot bağlantı başlığı, örnek ağ verileri](docs/sinyal.png)

## 3.2.1 ile yenilenen Windows arayüzü

Dalga desenli başlıkta bağlı ağın adını, adaptörü ve sinyal seviyesini görebilirsiniz. Tarama sırasında Wi-Fi simgesi hareket eder. Tarama tamamlandığında simge yeniden bağlantının sinyal seviyesini gösterir. Sinyal, fiziksel bağlantı hızı, hız testi ve HTTPS yanıt süresi farklı renklerde gösterilir.

Üst çubuktaki **Animasyon** anahtarı hareketleri kapatır. Uygulama bu seçimi hatırlar. Sekme değiştirmek için **Ctrl+1** (Ağlar), **Ctrl+2** (Tanılama ve araçlar) ve **Ctrl+3** (Olay günlüğü) kısayollarını kullanabilirsiniz.

## Bağlantı performansı

**Ağlar → Mevcut ağı ölç** ile onaylı bir açık ağda ölçüm yapın. **Tanılama ve araçlar → Bağlantı performansı** paneli aynı erişim noktasındaki son 30 dakikayı özetler. Son altı turda HTTPS yanıt süresinin nasıl değiştiğini ve son iki hız ölçümünde ortak sunuculardan alınan sonuçları gösterir. Panel kendi başına internet trafiği oluşturmaz.

Güncel kaynak kodu için [main dalının ZIP dosyasını](https://github.com/Ahmethan-5032/WiFiPilot/archive/refs/heads/main.zip) kullanabilirsiniz. Sürümler sayfasındaki v3.1 paketi bu paneli içermez.

## Başlarken

1. Yukarıdaki ZIP dosyasını veya [Sürümler](https://github.com/Ahmethan-5032/WiFiPilot/releases) sayfasında seçtiğiniz sürümün **Source code (zip)** dosyasını indirip klasöre çıkarın. **ui** klasörünü uygulamanın yanında tutun.
2. Python 3.10 veya üzeri, Tkinter ve Windows curl.exe ile **Baslat.cmd** dosyasını çalıştırın. Ön kontrol için **Sistem-Kontrol.cmd** dosyasını kullanabilirsiniz.
3. Yalnızca kullanım izniniz olan ağları onaylayın. **Mevcut ağı ölç** ile başlayın. Hız testleri internet kotası kullanır. Ağ karşılaştırması bağlantıyı geçici olarak kesebilir.

**Tanılama ve araçlar** sekmesinde adaptör yeteneklerini inceleyebilir, **Sürüm merkezi** üzerinden resmî GitHub yayınlarını açabilirsiniz. Sürücüde 802.11be desteği görünmesi etkin bağlantının Wi-Fi 7 olduğunu kanıtlamaz. Güncellemeleri kullanıcı indirip kurar.

## Windows EXE oluşturma

Kaynak klasöründe `python build_windows.py --build-only` komutunu çalıştırın. Betik geçici bir Python ortamında derleme bağımlılıklarını indirir, testleri çalıştırır ve oluşturduğu EXE dosyasını çevrimdışı denetler. Başarılı olursa **dist/WiFiPilot.exe** dosyasını kurulum yapmadan açabilirsiniz.

## Test ve belgeler

- Otomatik testleri kaynak klasöründe `python -m unittest discover -v` ile çalıştırabilirsiniz.
- [Kullanım kılavuzu](OKU_BENI.txt) ve [sürüm merkezi](SURUM_MERKEZI.txt)
- [Test sonuçları](TEST_SONUCLARI.txt)

Bu bir ön sürümdür. Otomatik testler fiziksel adaptörle ağ geçişi ve hız testinin yerini tutmaz.
