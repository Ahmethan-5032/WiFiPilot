# WiFiPilot 3.1 Preview

Windows 10 ve 11 için Wi-Fi ölçüm ve karşılaştırma aracı. Onayladığınız açık ağların hızını, HTTPS yanıt süresini ve bağlantı kararlılığını karşılaştırır.

## Başlarken

1. [Sürümler](https://github.com/Ahmethan-5032/WiFiPilot/releases) sayfasından istediğiniz sürümün **Source code (zip)** dosyasını indirip klasöre çıkarın.
2. Python 3.10 veya üzeri, Tkinter ve Windows curl.exe ile **Baslat.cmd** dosyasını çalıştırın. Ön kontrol için **Sistem-Kontrol.cmd** dosyasını kullanabilirsiniz.
3. Yalnızca kullanım izniniz olan ağları onaylayın. **Mevcut ağı ölç** ile başlayın. Hız testleri internet kotası kullanır. Ağ karşılaştırması bağlantıyı geçici olarak kesebilir.

**Tanılama ve araçlar** sekmesinde adaptör yeteneklerini inceleyebilir, **Sürüm merkezi** üzerinden resmî GitHub yayınlarını açabilirsiniz. Sürücüde 802.11be desteği görünmesi etkin bağlantının Wi-Fi 7 olduğunu kanıtlamaz. Güncellemeleri kullanıcı indirip kurar.

## Test ve belgeler

- Otomatik testleri kaynak klasöründe `python -m unittest discover -v` ile çalıştırabilirsiniz.
- [Kullanım kılavuzu](OKU_BENI.txt) ve [sürüm merkezi](SURUM_MERKEZI.txt)
- [Test sonuçları](TEST_SONUCLARI.txt)

Bu bir ön sürümdür. Otomatik testler fiziksel adaptörle ağ geçişi ve hız testinin yerini tutmaz.
