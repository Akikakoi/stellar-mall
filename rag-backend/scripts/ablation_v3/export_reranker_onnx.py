"""把 bge-reranker-v2-m3 导出为 ONNX 并做 INT8 动态量化。

用法（cwd 为 rag-backend，需 transformers + torch + onnxruntime）：
  python scripts/ablation_v3/export_reranker_onnx.py
默认读取 ./data/models/bge-reranker-v2-m3，输出
./data/models/bge-reranker-v2-m3/onnx/model_quantized.onnx。
中间 fp32 ONNX 导出到临时目录，量化成功后删除，避免多占 2GB+。
"""
from __future__ import annotations

import argparse
import shutil
import tempfile
import time
from pathlib import Path

import torch


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-dir", type=Path,
                        default=Path("./data/models/bge-reranker-v2-m3"))
    parser.add_argument("--opset", type=int, default=14)
    args = parser.parse_args()

    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    model_dir: Path = args.model_dir
    out_dir = model_dir / "onnx"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "model_quantized.onnx"

    t0 = time.time()
    tokenizer = AutoTokenizer.from_pretrained(str(model_dir))
    model = AutoModelForSequenceClassification.from_pretrained(str(model_dir))
    model.eval()
    print(f"[export] 模型加载 {time.time() - t0:.1f}s")

    dummy = tokenizer(["查询", "候选片段"], padding=True, truncation=True,
                      max_length=16, return_tensors="pt")
    inputs = (dummy["input_ids"], dummy["attention_mask"])
    input_names = ["input_ids", "attention_mask"]
    if "token_type_ids" in dummy:
        inputs = inputs + (dummy["token_type_ids"],)
        input_names.append("token_type_ids")

    tmp_dir = Path(tempfile.mkdtemp(prefix="bge_reranker_onnx_"))
    fp32_path = tmp_dir / "model.onnx"
    try:
        t1 = time.time()
        with torch.no_grad():
            torch.onnx.export(
                model,
                inputs,
                str(fp32_path),
                input_names=input_names,
                output_names=["logits"],
                dynamic_axes={
                    "input_ids": {0: "batch", 1: "seq"},
                    "attention_mask": {0: "batch", 1: "seq"},
                    **({"token_type_ids": {0: "batch", 1: "seq"}}
                       if "token_type_ids" in input_names else {}),
                    "logits": {0: "batch"},
                },
                opset_version=args.opset,
                do_constant_folding=True,
                dynamo=False,
            )
        print(f"[export] fp32 导出 {time.time() - t1:.1f}s "
              f"size={fp32_path.stat().st_size / 1e9:.2f}GB")

        from onnxruntime.quantization import QuantType, quantize_dynamic

        t2 = time.time()
        quantize_dynamic(
            model_input=str(fp32_path),
            model_output=str(out_path),
            per_channel=False,
            reduce_range=False,
            weight_type=QuantType.QInt8,
            op_types_to_quantize=["MatMul", "Gather"],
        )
        print(f"[export] INT8 量化 {time.time() - t2:.1f}s "
              f"size={out_path.stat().st_size / 1e9:.2f}GB -> {out_path}")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    print(f"[export] 完成 总耗时 {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
