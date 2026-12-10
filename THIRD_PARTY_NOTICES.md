# Hinweise zu Software und Daten von Dritten

Face Manager steht unter der [MIT-Lizenz](LICENSE). Die Anwendung nutzt Software, Modelle und Daten von Dritten, die eigenen Lizenzbedingungen unterliegen. Diese Datei nennt die wichtigsten Komponenten und ihre Lizenzen. Sie ist keine Rechtsberatung. Maßgeblich sind die Lizenztexte, die den jeweiligen Paketen beiliegen.

Die Angaben mit „geprüft“ stammen aus den Metadaten und Lizenzdateien der installierten Pakete, aus den auf PyPI veröffentlichten Metadaten und Wheels der Release-Versionen bzw. aus `frontend/package-lock.json`. Wo es auf die Quelle ankommt, steht sie in der Spalte „Stand“. Angaben mit „nicht geprüft“ stammen aus der Dokumentation der Projekte und wurden nicht an einem installierten Paket bestätigt. Die Pakete der Installer werden bei jedem Release neu aufgelöst. Die tatsächlich enthaltenen Versionen stehen im Paketinventar des jeweiligen Release (`scripts/inventory-dependencies.py`).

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

**LGPL-Komponenten** (FFmpeg und weitere Bibliotheken im OpenCV-Wheel, auf Ubuntu zusätzlich easydict) werden unverändert eingebunden. Die Bibliotheken im OpenCV-Wheel liegen als eigene Shared Libraries bei und lassen sich ersetzen; easydict liegt auf Ubuntu als Python-Quelltext vor. Der Quelltext ist bei den Upstream-Projekten erhältlich: [FFmpeg](https://ffmpeg.org/download.html) · [opencv-python](https://github.com/opencv/opencv-python/releases) · [easydict](https://github.com/makinacorpus/easydict).

## Frontend-Laufzeitabhängigkeiten

Quelle: `frontend/package.json` (`dependencies`) und `frontend/package-lock.json`. Alle Lizenzen sind geprüft.

| Paket | Lizenz |
| --- | --- |
| react | MIT |
| react-dom | MIT |
| react-masonry-css | MIT |
| qrcode-generator | MIT |
| scheduler (von react-dom) | MIT |
| loose-envify, js-tokens (von react) | MIT |

Entwicklungswerkzeuge (Vite, TypeScript und weitere) gelangen nicht in die Installer.

## Mitgelieferte Modell- und Datenbestände

**MobileNetV2 (Bildähnlichkeit).** Die Gewichte unter `backend/models/visual-assets/` stehen unter der BSD-3-Clause-Lizenz (Copyright Soumith Chintala 2016). Der Lizenztext liegt in `backend/models/visual-assets/LICENSE` und wird mit der App ausgeliefert.

**SigLIP 2 Base Patch16 224 (Inhaltssuche).** Die Apache-2.0-Lizenz gilt für das INT8-Modellpaket (Quelle: [Google SigLIP 2](https://huggingface.co/google/siglip2-base-patch16-224)). Das Paket wird nicht mitgeliefert, sondern erst auf Wunsch heruntergeladen und über Prüfsummen verifiziert. Details stehen in `model-assets/README.md`.

**Karten- und Reliefdaten.**
- Natural Earth (Land, Grenzen, Länder, Seen, Flüsse, Orte, Schummerung, Druckrelief unter `frontend/public/map/print-relief/`): gemeinfrei. [Nutzungsbedingungen](https://www.naturalearthdata.com/about/terms-of-use/)
- NASA Blue Marble Next Generation (`world-satellite.webp`): Bildmaterial der NASA Earth Observatory (Reto Stöckli, NASA Goddard Space Flight Center), nutzbar mit Quellenangabe. [Richtlinien](https://www.nasa.gov/nasa-brand-center/images-and-media/)
- Herkunft und Verarbeitung: `frontend/src/components/map/world-land.LICENSE.md`.

**Online-Kartenkacheln (optional, nach Aktivierung).**
- OpenFreeMap-Vektorkacheln mit Daten der OpenStreetMap-Mitwirkenden (ODbL) und dem OpenMapTiles-Schema. [OpenFreeMap](https://openfreemap.org/tos/) · [OpenStreetMap](https://www.openstreetmap.org/copyright)
- EOX Terrain Light und EOxCloudless (EOX IT Services GmbH, geänderte Copernicus-Sentinel-Daten 2016 und 2017, CC BY 4.0). [EOX](https://maps.eox.at/#data) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

Die Namensnennung erscheint in der Karte und in exportierten Bildern.

## InsightFace und das Gesichtsmodell `buffalo_l`

Face Manager verwendet die Bibliothek [InsightFace](https://github.com/deepinsight/insightface). Der Bibliotheks-Code steht unter der MIT-Lizenz.

Die vortrainierten Gewichte `buffalo_l` gehören **nicht** zum Lieferumfang von Face Manager. Bei der ersten Gesichtserkennung lädt die App sie vom offiziellen InsightFace-Release (`https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip`). Für ihre Nutzung gelten die Bedingungen von InsightFace. InsightFace gibt an, dass die vortrainierten Modelle nur für nicht-kommerzielle Forschungszwecke bereitstehen. Die MIT-Lizenz von Face Manager erstreckt sich **nicht** auf diese Gewichte. Eine kommerzielle Lizenz für die Modelle kannst du bei InsightFace anfragen (`recognition-oss-pack@insightface.ai`). Prüfe diese Bedingungen, bevor du Face Manager kommerziell einsetzt. [Lizenzhinweis von InsightFace](https://github.com/deepinsight/insightface#license) (geprüft am README des Projekts)

Face Manager prüft die heruntergeladenen Gewichte anhand fest hinterlegter SHA-256-Werte.

## NVIDIA-CUDA-Laufzeitbibliotheken

Der Windows-Installer und das Ubuntu-Paket enthalten diese Bibliotheken, damit die Grafikkartenbeschleunigung ohne weitere Installation funktioniert. Sie stehen unter der proprietären NVIDIA-Lizenz (NVIDIA Software License Agreement bzw. CUDA Toolkit EULA) und nicht unter der MIT-Lizenz. Enthaltene Pakete: `nvidia-cuda-runtime-cu12`, `nvidia-cuda-nvrtc-cu12`, `nvidia-nvjitlink-cu12`, `nvidia-cublas-cu12`, `nvidia-cufft-cu12`, `nvidia-curand-cu12` und `nvidia-cudnn-cu12`. Der Grafiktreiber gehört nicht dazu. Die Lizenztexte (`License.txt` aus den Paketen) liegen dem Installer bei, siehe „Mitgelieferte Lizenztexte“ (geprüft: jedes der genannten Wheels enthält eine `License.txt`). [CUDA Toolkit EULA](https://docs.nvidia.com/cuda/eula/index.html)

## OpenVINO

Unter Windows stammt die OpenVINO-Laufzeit (`openvino.dll`, Geräte-Plugins, Frontends und Intel TBB) aus dem Wheel `onnxruntime-ep-openvino`, nicht aus dem Paket `openvino` (siehe `packaging/windows/openvino_runtime.py`). Dieses Wheel steht laut Metadaten unter der **MIT-Lizenz** (geprüft am Windows-Wheel 1.8.1); es enthält keine eigene Lizenzdatei. Das Ubuntu-Wheel wurde nicht untersucht; es soll gleich aufgebaut sein (nicht geprüft). Das OpenVINO-Projekt steht unter Apache-2.0 ([openvino auf PyPI](https://pypi.org/project/openvino/), geprüft), und Intel TBB steht unter Apache-2.0 (nicht geprüft). Dass jede im Wheel enthaltene Bibliothek (etwa die NPU-Compiler-Bibliotheken) ebenfalls unter Apache-2.0 steht, ist **nicht geprüft**. Beide Komponenten sind für die Beschleunigung auf Intel-Hardware enthalten. [OpenVINO](https://github.com/openvinotoolkit/openvino) · [onnxruntime-ep-openvino](https://pypi.org/project/onnxruntime-ep-openvino/)
