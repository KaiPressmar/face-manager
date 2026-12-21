# Hinweise zu Software und Daten von Dritten

Der eigene Quellcode von Face Manager steht unter der [MIT-Lizenz](LICENSE). Die Anwendung nutzt Software, Modelle und Daten von Dritten, die eigenen Bedingungen unterliegen. Diese Datei nennt die wichtigsten Komponenten und ihre Lizenzen. Maßgeblich sind die Bedingungen der konkret verwendeten Dateien und ihrer Quellen.

Die Angaben mit „geprüft“ stammen aus Paketmetadaten, Lizenzdateien, veröffentlichten Wheels bzw. aus `frontend/package-lock.json`. Wo es auf die Quelle ankommt, steht sie in der Spalte „Stand“. Angaben mit „nicht geprüft“ stammen aus der Dokumentation der Projekte und wurden nicht an einem installierten Paket bestätigt. Das Quellinventar (`scripts/inventory-dependencies.py`) enthält die deklarierten Python-Anforderungen und das Frontend-Lockfile, aber keine Liste der tatsächlich gebündelten Python-Paketversionen oder nativen Bibliotheken. Ubuntu-Pakete enthalten mit `/opt/face-manager/bundle-manifest.json` eine separate Liste der eingebauten Python-Paketversionen.

## Python-Laufzeitabhängigkeiten

Quellen: `backend/requirements.txt`, `backend/requirements-desktop-gpu.txt` und `packaging/linux/requirements.txt`.

| Paket | Lizenz | Stand |
| --- | --- | --- |
| aioquic | BSD-3-Clause | geprüft |
| cryptography | Apache-2.0 oder BSD-3-Clause | geprüft |
| fastapi | MIT | geprüft |
| hnswlib | Apache-2.0 | geprüft |
| insightface 0.7.3 (Code) | MIT, siehe Abschnitt zu InsightFace | geprüft (PyPI-Metadaten und README des Pakets) |
| numpy | BSD-3-Clause und weitere (0BSD, MIT, Zlib, CC0-1.0 für gebündelte Teile) | geprüft |
| onnxruntime-gpu | MIT | geprüft (PyPI-Metadaten 1.23.2 und 1.26.0) |
| onnxruntime-ep-openvino | MIT (nur der Plugin-Code; die mitgelieferten OpenVINO-Bibliotheken siehe Abschnitt „OpenVINO“) | geprüft (Wheel-Metadaten 1.8.1 für Windows) |
| opentelemetry-api | Apache-2.0 | geprüft |
| pillow | MIT-CMU | geprüft |
| psutil | BSD-3-Clause | geprüft |
| pywebview | BSD-3-Clause | geprüft (PyPI-Metadaten 5.4) |
| tokenizers | Apache-2.0 | geprüft |
| uvicorn | BSD-3-Clause | geprüft |
| PyInstaller (nur Windows-Build) | GPL-2.0-or-later mit Sonderausnahme, die die Nutzung zum Erstellen und Verteilen auch nicht-freier Programme erlaubt. Der Bootloader im Installer fällt unter diese Ausnahme. | geprüft (PyPI-Metadaten 6.22.3) |

Wichtige mitgelieferte Folgeabhängigkeiten: starlette (BSD-3-Clause), pydantic (MIT), onnx (Apache-2.0), scipy (BSD-3-Clause, geprüft: PyPI-Metadaten), scikit-image (BSD-3-Clause, geprüft: PyPI-Metadaten), requests (Apache-2.0), protobuf (BSD-3-Clause), ml_dtypes (Apache-2.0), typing_extensions (PSF-2.0), websockets (BSD-3-Clause), httptools (MIT), uvloop (MIT oder Apache-2.0), watchfiles (MIT), PyYAML (MIT), python-dotenv (BSD-3-Clause), click (BSD-3-Clause), h11 (MIT), anyio (MIT). Die vollständige Liste liefert der Paketinventar-Lauf.

Weitere Folgeabhängigkeiten von InsightFace 0.7.3 (geprüft an `setup.py` des Pakets und den PyPI-Metadaten der genannten Versionen):

| Paket | Lizenz | Enthalten in |
| --- | --- | --- |
| opencv-python-headless (OpenCV-Python) | Apache-2.0; das Wheel bringt FFmpeg und weitere Bibliotheken unter LGPL (Version 2.1 bzw. 3.0 je nach Bibliothek, laut `LICENSE-3RD-PARTY.txt`) und libvpx (BSD-3-Clause) als getrennte, austauschbare Shared Libraries mit | Windows und Ubuntu |
| albumentations 2.0.x (inkl. albucore) | MIT | Windows und Ubuntu (wird beim Import von `insightface.app` geladen) |
| tqdm | MPL-2.0 und MIT | Windows und Ubuntu |
| certifi (über requests) | MPL-2.0 | Windows und Ubuntu |
| matplotlib | Matplotlib-Lizenz (PSF-basiert) | Ubuntu (im privaten Paketverzeichnis); unter Windows nur, falls importiert |
| scikit-learn | BSD-3-Clause | Ubuntu; unter Windows nur, falls importiert |
| prettytable | BSD-3-Clause | Ubuntu; unter Windows nur, falls importiert |
| cython (nur Build-Abhängigkeit von InsightFace) | Apache-2.0 | Ubuntu (im privaten Paketverzeichnis); wird nicht ausgeführt |
| easydict | LGPL-3.0 | Ubuntu (im privaten Paketverzeichnis, als lesbarer und austauschbarer Python-Quelltext); wird von Face Manager nicht importiert |

Nur Windows (Abhängigkeiten von pywebview 5.4, geprüft an den PyPI-Metadaten): bottle (MIT), proxy_tools (MIT), pythonnet (MIT), clr_loader (MIT, geprüft an der Lizenzdatei im Wheel 0.3.1).

Hinweis zu albumentations: InsightFace 0.7.3 verlangt `albumentations` ohne Versionsgrenze. Die Release-Anforderungen begrenzen es auf `<2.1` (MIT). Der Nachfolger AlbumentationsX steht unter AGPL-3.0, und `scripts/check-python-dependencies.py` bricht ab, wenn er installiert ist.

Die enthaltenen Versionen können sich zwischen Releases ändern. Die Lizenztexte der tatsächlich enthaltenen Pakete liegen der App bei (siehe „Mitgelieferte Lizenztexte“).

## Mitgelieferte Lizenztexte

Die Installer legen die Lizenzdateien der enthaltenen Python-Pakete (aus den `*.dist-info`-Ordnern) ab, darunter die NVIDIA-Lizenztexte `License.txt` sowie `LICENSE.txt` und `LICENSE-3RD-PARTY.txt` von OpenCV:
- Windows: `<Installationsordner>\_internal-<Version>\licenses\<Paket>-<Version>\`
- Ubuntu: `/usr/share/doc/face-manager/third-party/<Paket>-<Version>/`

**MPL-2.0-Komponenten (certifi, tqdm)** werden unverändert verwendet. Ihr Quelltext ist auf den Projektseiten verfügbar: [certifi](https://pypi.org/project/certifi/) · [tqdm](https://github.com/tqdm/tqdm).

**LGPL-Komponenten** (FFmpeg und weitere Bibliotheken im OpenCV-Wheel, auf Ubuntu zusätzlich easydict) werden unverändert eingebunden. Die Bibliotheken im OpenCV-Wheel liegen als eigene Shared Libraries bei; easydict liegt auf Ubuntu als Python-Quelltext vor. Allgemeine Links zu Upstream-Quellen ersetzen nicht den Nachweis für die tatsächlich weitergegebenen Binärdateien: Für jedes Release sind die genauen Bibliotheken und Versionen, der passende Quelltext einschließlich Änderungen und Build-Konfiguration sowie die Bedingungen der jeweils geltenden LGPL-Fassung zu prüfen. Das betrifft auch Austauschbarkeit und Reverse Engineering für das Debugging geänderter Bibliotheken. [FFmpeg-Lizenzhinweise und Checkliste](https://ffmpeg.org/legal.html) · [opencv-python](https://github.com/opencv/opencv-python/releases) · [easydict](https://github.com/makinacorpus/easydict).

## Frontend-Laufzeitabhängigkeiten

Desktop und öffentliche WLAN-Startseite liefern im Build eine `LICENSES.txt` mit der Projektlizenz und den vollständigen Lizenztexten der tatsächlich enthaltenen npm-Komponenten. Bei der WLAN-Startseite steht die Datei direkt neben der Startseite. Die Desktop-Pakete enthalten sie neben der gebauten App-Oberfläche.

| Paket | Lizenz |
| --- | --- |
| react | MIT |
| react-dom | MIT |
| react-masonry-css | MIT |
| qrcode-generator | MIT |
| scheduler (von react-dom) | MIT |

Entwicklungswerkzeuge werden nicht als Programme mitgeliefert. Lizenzhinweise für eingebettete Vite-Hilfsfunktionen stehen ebenfalls in `LICENSES.txt`.

## Mitgelieferte Modell- und Datenbestände

**MobileNetV2 (Bildähnlichkeit).** Mitgeliefert ist der aus TorchVision abgeleitete ONNX-Graph ohne die externen Gewichte. Für den Graphen liegt BSD-3-Clause (Copyright Soumith Chintala 2016) in `backend/models/visual-assets/LICENSE` bei. Face Manager lädt beim Aktivieren der Bildähnlichkeit den offiziellen TorchVision-Checkpoint `IMAGENET1K_V1` von PyTorch. Die BSD-Lizenz des TorchVision-Codes ist kein Nachweis für die Rechte an den Gewichten oder Trainingsdaten; [TorchVision weist ausdrücklich auf gesonderte Bedingungen hin](https://docs.pytorch.org/vision/0.22/models.html#general-information-on-pre-trained-weights).

**SigLIP 2 Base Patch16 224 (Inhaltssuche).** Die [fest referenzierte Google-Modellkarte](https://huggingface.co/google/siglip2-base-patch16-224/tree/75de2d55ec2d0b4efc50b3e9ad70dba96a7b2fa2) nennt Apache-2.0. Das INT8-Paket ist nicht Bestandteil der Installer, wird aber vom Projekt über Git LFS weitergegeben und auf Wunsch von GitHub geladen. Das geprüfte Archiv enthält den Apache-2.0-Lizenztext sowie Hinweise zu Google, zum nachgelagerten Timich-ONNX-Export und zur Quantisierung durch Face Manager. Die Lizenz- und Herkunftskette des Zwischenexports ist bei Änderungen gesondert zu prüfen. Details stehen in [model-assets/README.md](model-assets/README.md).

**Karten- und Reliefdaten.**
- Natural Earth (Land, Grenzen, Länder, Seen, Flüsse, Orte, Schummerung, Druckrelief unter `frontend/public/map/print-relief/`): gemeinfrei. [Nutzungsbedingungen](https://www.naturalearthdata.com/about/terms-of-use/)
- NASA Blue Marble Next Generation (`world-satellite.webp`): Bildmaterial der NASA Earth Observatory (Reto Stöckli, NASA Goddard Space Flight Center), nutzbar mit Quellenangabe. [Richtlinien](https://www.nasa.gov/nasa-brand-center/images-and-media/)
- Herkunft und Verarbeitung: `frontend/src/components/map/world-land.LICENSE.md`.

**Online-Kartenkacheln (optional, nach Aktivierung).**
- OpenFreeMap-Vektorkacheln mit Daten der OpenStreetMap-Mitwirkenden (ODbL) und dem OpenMapTiles-Schema. [OpenFreeMap](https://openfreemap.org/tos/) · [OpenStreetMap](https://www.openstreetmap.org/copyright)
- EOX Terrain Light: Geländekarte von EOX mit Daten der OpenStreetMap-Mitwirkenden und weiteren Quellen. [EOX-Quellen und Namensnennung](https://maps.eox.at/#data)
- EOxCloudless (EOX IT Services GmbH, geänderte Copernicus-Sentinel-Daten 2016 und 2017, CC BY 4.0). [EOxCloudless](https://cloudless.eox.at/documentation/faq) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

Die Namensnennung erscheint in der Karte und in exportierten Bildern.

**Fotos in README und Dokumentation.** Quellen stehen in den [Bildnachweisen](docs/screenshots/photo-credits.md). Die Rechte am Foto und die Rechte erkennbarer Personen sind getrennt zu beurteilen; ein als gemeinfrei ausgewiesenes Bild ist keine generelle Freigabe zur Namens-, Porträt- oder Werbenutzung.

## InsightFace und das Gesichtsmodell `buffalo_l`

Face Manager verwendet die Bibliothek [InsightFace](https://github.com/deepinsight/insightface). Der Bibliotheks-Code steht unter der MIT-Lizenz.

Die vortrainierten Gewichte `buffalo_l` gehören **nicht** zum Lieferumfang von Face Manager. Bei der ersten Gesichtserkennung lädt die App sie vom [offiziellen InsightFace-Release](https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip). Der [Lizenzhinweis zu v0.7](https://github.com/deepinsight/insightface/tree/v0.7#license) beschränkt die Nutzung auf nichtkommerzielle Forschung, unabhängig davon, ob der Download automatisch oder manuell erfolgt. Private Fotoverwaltung ist nicht automatisch Forschung. Für eine anderweitige Nutzung ist eine passende Freigabe von InsightFace zu klären (`recognition-oss-pack@insightface.ai`). Die MIT-Lizenz von Face Manager gilt nicht für die Gewichte.

Face Manager prüft die heruntergeladenen Gewichte anhand fest hinterlegter SHA-256-Werte.

## NVIDIA-CUDA-Laufzeitbibliotheken

Der Windows-Installer und das Ubuntu-Paket enthalten diese Bibliotheken, damit die Grafikkartenbeschleunigung ohne weitere Installation funktioniert. Sie stehen unter der proprietären NVIDIA-Lizenz (NVIDIA Software License Agreement bzw. CUDA Toolkit EULA) und nicht unter der MIT-Lizenz. Enthaltene Pakete: `nvidia-cuda-runtime-cu12`, `nvidia-cuda-nvrtc-cu12`, `nvidia-nvjitlink-cu12`, `nvidia-cublas-cu12`, `nvidia-cufft-cu12`, `nvidia-curand-cu12` und `nvidia-cudnn-cu12`. Der Grafiktreiber gehört nicht dazu. Die Lizenztexte (`License.txt` aus den Paketen) liegen dem Installer bei, siehe „Mitgelieferte Lizenztexte“ (geprüft: jedes der genannten Wheels enthält eine `License.txt`). [CUDA Toolkit EULA](https://docs.nvidia.com/cuda/eula/index.html)

Die beiliegenden Texte allein belegen keine Freigabe für jede gebündelte Datei. Maßgeblich sind die Bedingungen der tatsächlich verwendeten Version und die darin genannten weiterverteilbaren Dateien, für cuDNN einschließlich der [eigenen Lizenzbedingungen](https://docs.nvidia.com/deeplearning/cudnn/latest/reference/sla.html).

## OpenVINO

Unter Windows stammt die OpenVINO-Laufzeit (`openvino.dll`, Geräte-Plugins, Frontends und Intel TBB) aus dem Wheel `onnxruntime-ep-openvino`, nicht aus dem Paket `openvino` (siehe `packaging/windows/openvino_runtime.py`). Dieses Wheel steht laut Metadaten unter der **MIT-Lizenz** (geprüft am Windows-Wheel 1.8.1); es enthält keine eigene Lizenzdatei. Das Ubuntu-Wheel wurde nicht untersucht; es soll gleich aufgebaut sein (nicht geprüft). Das OpenVINO-Projekt steht unter Apache-2.0 ([openvino auf PyPI](https://pypi.org/project/openvino/), geprüft), und Intel TBB steht unter Apache-2.0 (nicht geprüft). Dass jede im Wheel enthaltene Bibliothek (etwa die NPU-Compiler-Bibliotheken) ebenfalls unter Apache-2.0 steht, ist **nicht geprüft**. Beide Komponenten sind für die Beschleunigung auf Intel-Hardware enthalten. [OpenVINO](https://github.com/openvinotoolkit/openvino) · [onnxruntime-ep-openvino](https://pypi.org/project/onnxruntime-ep-openvino/)
