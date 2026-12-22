# Optionale Modelle für Face Manager

Die lokale Inhaltssuche verwendet SigLIP 2 Base Patch16 224 in der blockweise quantisierten INT8-Variante. Das Archiv enthält die Apache-2.0-Lizenz, Herkunft und Details der Quantisierung. Weitere Modelldaten werden beim Installieren anhand der Prüfsummen aus der App verifiziert.

| Archiv                                       |     Bytes | SHA-256                                                            |
| -------------------------------------------- | --------: | ------------------------------------------------------------------ |
| siglip2-base-224-block-int8-124a5ea25819.zip | 377366538 | `124a5ea25819f276ac9cd1cfe43a82a73e5c14f7f171b5841378a8e2014e320d` |

Das Projekt stellt das Archiv über Git LFS bereit; die Desktop-Installer enthalten es nicht. Für den normalen Quellcode-Checkout genügt die kleine Zeigerdatei. Die App ruft das Archiv erst nach Auswahl von „Modell herunterladen und installieren“ ab. Alternativ lässt sich dieselbe unveränderte ZIP-Datei manuell installieren.

Die Modellkarte der referenzierten Google-Revision nennt Apache-2.0. Das hier bereitgestellte Archiv enthält den Lizenztext, die Beschreibung der INT8-Änderungen in `quantization.json` und den Herkunftsnachweis des FP32-Zwischenexports in `tokenizer/timich-source-provenance.json`. Bei einem Modellwechsel müssen die Hinweise und Weitergaberechte für die tatsächlich enthaltenen Dateien geprüft werden; der Repository-Lizenztext allein deckt Modellartefakte nicht pauschal ab.

[Google-Modellrevision](https://huggingface.co/google/siglip2-base-patch16-224/tree/75de2d55ec2d0b4efc50b3e9ad70dba96a7b2fa2) · [Timich-ONNX-Export](https://github.com/rsahara/timich-agent/releases/tag/v0.4.5)
