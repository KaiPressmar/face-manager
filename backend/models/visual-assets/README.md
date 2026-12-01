# Visual photo encoder assets

`mobilenet.onnx` runs the MobileNetV2 feature extractor followed by global
average pooling and L2 normalization. It accepts a normalized NCHW float32
image of size 1 × 3 × 224 × 224 and returns a 1280-element embedding.
`mobilenet.json` pins the official TorchVision `IMAGENET1K_V1` checkpoint and
the ordered ZIP members used to reconstruct its external weights. Face Manager
fetches the checkpoint only when the user enables the visual index and checks
the SHA-256 of both the download and the reconstructed weights. [Model and preprocessing](https://docs.pytorch.org/vision/0.22/models/generated/torchvision.models.mobilenet_v2.html)

## Rebuild and compare the assets

Run from the repository root with Python 3.10 on x86-64 Linux. The build uses
CPU wheels for PyTorch and TorchVision. The runtime package needs ONNX Runtime
to read the graph.

```sh
encoder_build="$(mktemp -d)"
python3.10 -m venv "$encoder_build/venv"
"$encoder_build/venv/bin/python" -m pip install --index-url https://download.pytorch.org/whl/cpu \
  'torch==2.7.1+cpu' 'torchvision==0.22.1+cpu'
"$encoder_build/venv/bin/python" -m pip install \
  'onnx==1.23.2' 'numpy==2.2.6' 'protobuf==7.36.2' 'ml_dtypes==0.7.0'
curl --fail --location --output "$encoder_build/mobilenet_v2.pth" \
  https://download.pytorch.org/models/mobilenet_v2-7ebf99e0.pth
OMP_NUM_THREADS=1 "$encoder_build/venv/bin/python" scripts/build-visual-encoder.py \
  "$encoder_build/mobilenet_v2.pth" --output-dir "$encoder_build/rebuilt"
cmp backend/models/visual-assets/mobilenet.onnx "$encoder_build/rebuilt/mobilenet.onnx"
cmp backend/models/visual-assets/mobilenet.json "$encoder_build/rebuilt/mobilenet.json"
```

The script checks the full checkpoint hash before opening it with PyTorch.
An identical rebuild has these SHA-256 digests.

```text
938f8b9e15dd244dadd2554728e61fff535e269039f7ebc58236a628785170c7  mobilenet.onnx
0eecd78d831f18b2b88a127fcd4bd142943a4d0e859bf3b49709947b3510f0ee  mobilenet.json
```

The graph derives from TorchVision MobileNetV2 architecture code under the
BSD 3-Clause License. The external checkpoint comes from TorchVision. Follow
its pretrained-weight guidance on the source training data. [TorchVision license](LICENSE) · [Pretrained weight guidance](https://docs.pytorch.org/vision/0.22/models.html)
