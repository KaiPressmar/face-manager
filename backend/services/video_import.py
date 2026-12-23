"""Prepare video posters and keep one face crop for each continuous appearance."""

import os
from contextlib import contextmanager
from dataclasses import dataclass

import numpy as np
from PIL import Image

from .decode_workers import ImageDecodeError, SourceChangedError, VideoDecodeInterrupted
from .face_geometry import face_boxes_overlap
from .face_image_quality import face_comparison_quality
from .face_thumbnails import face_preview_content_version, write_face_thumbnails
from .photo_identity import RegisteredPhotoChanged, file_identity, open_registered_photo
from .video_decode import VideoReader


@contextmanager
def open_import_video(path, content_hash, identity):
    """Keep the original file open and verify it after reads through the decoder."""
    try:
        source, info = open_registered_photo(path, content_hash, identity)
    except RegisteredPhotoChanged as error:
        raise SourceChangedError(str(error)) from error
    with source:
        original = file_identity(info)

        def verify():
            if file_identity(os.fstat(source.fileno())) != original:
                raise SourceChangedError("Die Videodatei wurde während des Imports geändert.")

        try:
            with VideoReader(source) as video:
                yield video, verify
            verify()
        except (SourceChangedError, VideoDecodeInterrupted):
            raise
        except RegisteredPhotoChanged as error:
            raise SourceChangedError(str(error)) from error
        except OSError as error:
            verify()
            if error.errno is not None or getattr(error, "winerror", None) is not None:
                raise
            raise ImageDecodeError(str(error)) from error


@dataclass
class _Appearance:
    last_face: dict
    representative: dict


def _match_previous_appearances(previous: list[_Appearance], faces: list[dict]) -> dict[int, int]:
    """Only join unambiguous detections in consecutive samples."""
    matches: dict[int, list[int]] = {}
    candidates_per_appearance: dict[int, int] = {}
    for face_index, face in enumerate(faces):
        for appearance_index, appearance in enumerate(previous):
            last_face = appearance.last_face
            if not face_boxes_overlap(last_face["bbox"], face["bbox"], minimum_iou=0.25):
                continue
            if float(np.dot(last_face["embedding"], face["embedding"])) < 0.8:
                continue
            matches.setdefault(face_index, []).append(appearance_index)
            candidates_per_appearance[appearance_index] = candidates_per_appearance.get(appearance_index, 0) + 1
    return {
        face_index: options[0]
        for face_index, options in matches.items()
        if len(options) == 1 and candidates_per_appearance[options[0]] == 1
    }


def _representative_quality(face: dict) -> tuple[bool, int]:
    _, _, width, height = face["bbox"]
    return face["comparison_quality"] is None, width * height


def sample_video_faces(video: VideoReader, model, check_cancelled) -> list[dict]:
    """Treat interrupted or ambiguous sightings as separate candidates for review."""
    appearances: list[_Appearance] = []
    previous: list[_Appearance] = []
    for frame in video.sample_frames():
        check_cancelled()
        faces = [
            {
                **face,
                "comparison_quality": face_comparison_quality(frame.pixels, face["bbox"]),
                "video_time_ms": frame.timestamp_ms,
            }
            for face in model.detect_and_embed(frame.pixels)
        ]
        matches = _match_previous_appearances(previous, faces)
        current = []
        for index, face in enumerate(faces):
            if index not in matches:
                appearance = _Appearance(face, face)
                appearances.append(appearance)
            else:
                appearance = previous[matches[index]]
                appearance.last_face = face
                if _representative_quality(face) > _representative_quality(appearance.representative):
                    appearance.representative = face
            current.append(appearance)
        previous = current
    check_cancelled()
    return [appearance.representative for appearance in appearances]


def write_video_face_thumbnails(path, content_hash, identity, faces, face_times):
    grouped = {}
    for face_id, box in faces:
        grouped.setdefault(face_times[face_id], []).append((face_id, box))
    with open_import_video(path, content_hash, identity) as (video, verify):
        for timestamp, frame_faces in sorted(grouped.items()):
            frame = video.frame_at(timestamp)
            verify()
            with Image.fromarray(frame.pixels) as raw:
                write_face_thumbnails(face_preview_content_version(content_hash, timestamp), frame_faces, raw, 1)
