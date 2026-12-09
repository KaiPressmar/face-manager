# Hinweise zu Software und Daten von Dritten

Face Manager steht unter der [MIT-Lizenz](LICENSE). Die Anwendung nutzt Software, Modelle und Daten von Dritten, die eigenen Lizenzbedingungen unterliegen. Diese Datei nennt die wichtigsten Komponenten und ihre Lizenzen. Sie ist keine Rechtsberatung. Maßgeblich sind die Lizenztexte, die den jeweiligen Paketen beiliegen.

Die Angaben mit „geprüft“ stammen aus den Metadaten und Lizenzdateien der installierten Pakete bzw. aus `frontend/package-lock.json`. Angaben mit „nicht geprüft“ stammen aus der Dokumentation der Projekte und wurden nicht an einem installierten Paket bestätigt. Die Pakete der Installer werden bei jedem Release neu aufgelöst. Die tatsächlich enthaltenen Versionen stehen im Paketinventar des jeweiligen Release (`scripts/inventory-dependencies.py`).

## Python-Laufzeitabhängigkeiten

Quellen: `backend/requirements.txt`, `backend/requirements-desktop-gpu.txt` und `packaging/linux/requirements.txt`.

| Paket | Lizenz | Stand |
| --- | --- | --- |
| aioquic | BSD-3-Clause | geprüft |
| cryptography | Apache-2.0 oder BSD-3-Clause | geprüft |
| fastapi | MIT | geprüft |
| hnswlib | Apache-2.0 | geprüft |
| insightface (Code) | MIT, siehe Abschnitt zu InsightFace | nicht geprüft |
| numpy | BSD-3-Clause und weitere (0BSD, MIT, Zlib, CC0-1.0 für gebündelte Teile) | geprüft |
| onnxruntime-gpu | MIT | nicht geprüft |
| onnxruntime-ep-openvino | Apache-2.0 | nicht geprüft |
| opentelemetry-api | Apache-2.0 | geprüft |
| pillow | MIT-CMU | geprüft |
| psutil | BSD-3-Clause | geprüft |
| pywebview | BSD-3-Clause | nicht geprüft |
| tokenizers | Apache-2.0 | geprüft |
| uvicorn | BSD-3-Clause | geprüft |
| PyInstaller (nur Windows-Build) | GPL-2.0-or-later mit Ausnahme für gebündelte Programme | nicht geprüft |

Wichtige mitgelieferte Folgeabhängigkeiten: starlette (BSD-3-Clause), pydantic (MIT), onnx (Apache-2.0), opencv-python (Apache-2.0), scipy (BSD-3-Clause, nicht geprüft), scikit-image (BSD-3-Clause, nicht geprüft), tqdm (MPL-2.0 und MIT), requests (Apache-2.0), protobuf (BSD-3-Clause), ml_dtypes (Apache-2.0), typing_extensions (PSF-2.0), websockets (BSD-3-Clause), httptools (MIT), uvloop (MIT oder Apache-2.0), watchfiles (MIT), PyYAML (MIT), python-dotenv (BSD-3-Clause), click (BSD-3-Clause), h11 (MIT), anyio (MIT). Die vollständige Liste liefert der Paketinventar-Lauf.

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

Die vortrainierten Gewichte `buffalo_l` gehören **nicht** zum Lieferumfang von Face Manager. Bei der ersten Gesichtserkennung lädt die App sie vom offiziellen InsightFace-Release (`https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip`). Für ihre Nutzung gelten die Bedingungen von InsightFace. InsightFace gibt an, dass die vortrainierten Modelle nur für nicht-kommerzielle Forschungszwecke bereitstehen. Prüfe diese Bedingungen, bevor du Face Manager kommerziell einsetzt. [Lizenzhinweis von InsightFace](https://github.com/deepinsight/insightface#license)

Face Manager prüft die heruntergeladenen Gewichte anhand fest hinterlegter SHA-256-Werte.

## NVIDIA-CUDA-Laufzeitbibliotheken

Der Windows-Installer und das Ubuntu-Paket enthalten diese Bibliotheken, damit die Grafikkartenbeschleunigung ohne weitere Installation funktioniert. Sie stehen unter der proprietären NVIDIA-Lizenz (NVIDIA Software License Agreement bzw. CUDA Toolkit EULA) und nicht unter der MIT-Lizenz. Enthaltene Pakete: `nvidia-cuda-runtime-cu12`, `nvidia-cuda-nvrtc-cu12`, `nvidia-nvjitlink-cu12`, `nvidia-cublas-cu12`, `nvidia-cufft-cu12`, `nvidia-curand-cu12` und `nvidia-cudnn-cu12`. Der Grafiktreiber gehört nicht dazu. Der Lizenztext liegt den Paketen bei. [CUDA Toolkit EULA](https://docs.nvidia.com/cuda/eula/index.html)

## OpenVINO

Die OpenVINO-Laufzeit und der ONNX-Runtime-Ausführungsanbieter (`onnxruntime-ep-openvino`) von Intel stehen unter der Apache-2.0-Lizenz (nicht geprüft). Sie sind in den Installern für die Beschleunigung auf Intel-Hardware enthalten. [OpenVINO](https://github.com/openvinotoolkit/openvino)
