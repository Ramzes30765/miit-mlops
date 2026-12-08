import io
import os

import numpy as np
import tritonclient.http as httpclient
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from PIL import Image
from tritonclient.utils import InferenceServerException

from utils import postprocess_yolo_det


TRITON_URL = os.getenv("TRITON_URL", "127.0.0.1:18000")
MODEL_NAME = "yolo_det"
IMG_SIZE = (640, 640)

app = FastAPI()


def preprocess_image(file_bytes: bytes) -> tuple[np.ndarray, tuple[int, int]]:
    with Image.open(io.BytesIO(file_bytes)) as source:
        image = source.convert("RGB")
    original_size = image.size
    image = image.resize(IMG_SIZE, Image.Resampling.BILINEAR)

    pixels = np.asarray(image, dtype=np.float32) / np.float32(255)
    channels_first = pixels.transpose(2, 0, 1)
    tensor = np.ascontiguousarray(channels_first[None, ...])
    return tensor, original_size


def infer_detector(tensor: np.ndarray, url: str = TRITON_URL) -> np.ndarray:
    model_input = httpclient.InferInput("images", list(tensor.shape), "FP32")
    model_input.set_data_from_numpy(tensor)
    requested_output = httpclient.InferRequestedOutput("output0")

    with httpclient.InferenceServerClient(
        url=url, connection_timeout=5.0, network_timeout=30.0
    ) as client:
        response = client.infer(
            model_name=MODEL_NAME,
            model_version="1",
            inputs=[model_input],
            outputs=[requested_output],
        )

    return response.as_numpy("output0")


@app.post("/infer")
def infer(file: UploadFile = File(...), model_name: str = Form(MODEL_NAME)):
    if model_name != MODEL_NAME:
        raise HTTPException(status_code=400, detail="Unknown model_name")

    try:
        tensor, original_size = preprocess_image(file.file.read())
    except (Image.DecompressionBombError, OSError) as error:
        raise HTTPException(status_code=400, detail="Invalid image") from error

    try:
        raw_output = infer_detector(tensor)
    except (InferenceServerException, OSError) as error:
        raise HTTPException(status_code=502, detail="Triton request failed") from error

    detections = postprocess_yolo_det(raw_output, original_size, IMG_SIZE)
    return {
        "model_name": MODEL_NAME,
        "num_detections": len(detections),
        "detections": detections,
    }

