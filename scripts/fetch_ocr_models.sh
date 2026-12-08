#!/bin/sh
# Модели PP-OCRv5 (восточнославянские языки) для RapidOCR. Необязательны: без них сервис работает на моделях из пакета.
# Использование: scripts/fetch_ocr_models.sh /opt/ocr-models   (каталог потом указать в OCR_MODELS_DIR)
set -e
DIR="${1:-/opt/ocr-models}"
mkdir -p "$DIR"
REL=https://github.com/GreatV/oar-ocr/releases/download/v0.3.0
curl -fsSL -o "$DIR/eslav_pp-ocrv5_mobile_rec.onnx" "$REL/eslav_pp-ocrv5_mobile_rec.onnx"
curl -fsSL -o "$DIR/pp-ocrv5_mobile_det.onnx" "$REL/pp-ocrv5_mobile_det.onnx"
curl -fsSL -o "$DIR/ppocrv5_eslav_dict.txt" https://raw.githubusercontent.com/PaddlePaddle/PaddleOCR/main/ppocr/utils/dict/ppocrv5_eslav_dict.txt
