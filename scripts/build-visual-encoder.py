#!/usr/bin/env python3
"""Rebuild the MobileNetV2 graph and external-weight recipe."""

import argparse
import hashlib
import io
import json
import zipfile
from pathlib import Path


CHECKPOINT_SHA256 = "7ebf99e03e254b273379b23edca7ec0da9f48273b23a332b93c1c99d49e86e8f"


def build(checkpoint: Path, output_dir: Path) -> None:
    checkpoint_data = checkpoint.read_bytes()
    if hashlib.sha256(checkpoint_data).hexdigest() != CHECKPOINT_SHA256:
        raise ValueError("Checkpoint does not match the pinned TorchVision IMAGENET1K_V1 weights.")

    import onnx
    import torch
    from onnx.external_data_helper import set_external_data
    from torchvision.models import mobilenet_v2

    class Encoder(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.layers = mobilenet_v2(weights=None).features

        def forward(self, image):
            return torch.nn.functional.normalize(self.layers(image).mean((2, 3)), dim=1)

    state = torch.load(io.BytesIO(checkpoint_data), weights_only=True, map_location="cpu")
    encoder = Encoder().eval()
    encoder.layers.load_state_dict({
        name.removeprefix("features."): tensor
        for name, tensor in state.items()
        if name.startswith("features.")
    })
    exported = io.BytesIO()
    torch.onnx.export(
        encoder, torch.zeros((1, 3, 224, 224)), exported,
        input_names=["pixel_values"], output_names=["embedding"], opset_version=17,
        do_constant_folding=False, dynamo=False,
    )
    graph = onnx.load_model_from_string(exported.getvalue())

    chunks: dict[str, tuple[int, int]] = {}
    offset = 0
    with zipfile.ZipFile(io.BytesIO(checkpoint_data)) as archive:
        by_digest = {
            hashlib.sha256(archive.read(name)).digest(): name
            for name in archive.namelist()
            if "/data/" in name
        }
        for tensor in graph.graph.initializer:
            data = tensor.raw_data
            name = by_digest.get(hashlib.sha256(data).digest())
            if not name or not data:
                raise ValueError(f"{tensor.name} has no matching checkpoint tensor.")
            if name not in chunks:
                chunks[name] = (offset, len(data))
                offset += len(data)
            location, length = chunks[name]
            set_external_data(tensor, location="mobilenet.weights", offset=location, length=length)
            tensor.ClearField("raw_data")
            tensor.data_location = onnx.TensorProto.EXTERNAL

        checksum = hashlib.sha256()
        for name in chunks:
            checksum.update(archive.read(name))

    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "mobilenet.onnx").write_bytes(graph.SerializeToString())
    recipe = {
        "checkpoint_sha256": CHECKPOINT_SHA256,
        "weights_sha256": checksum.hexdigest(),
        "chunks": [[name, length] for name, (_, length) in chunks.items()],
    }
    (output_dir / "mobilenet.json").write_bytes((json.dumps(recipe, indent=2) + "\n").encode())
    print(f"{len(chunks)} tensors, {offset} weight bytes, SHA-256 {checksum.hexdigest()}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", type=Path, help="Local copy of mobilenet_v2-7ebf99e0.pth")
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    build(args.checkpoint, args.output_dir)


if __name__ == "__main__":
    main()
