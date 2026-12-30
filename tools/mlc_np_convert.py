"""Run `mlc_llm convert_weight` with a NumPy group quantizer.

MLC's own quantizer JIT-compiles a TVM kernel on the CPU, and the current
CPU wheels segfault while doing that (exit 139) on Kaggle and on plain
Linux boxes alike. The q4f16_1 maths is simple, so this module swaps in a
NumPy version of GroupQuantize.quantize_weight that produces the same
packed int4 + float16 scale tensors, then hands control back to MLC for
naming, sharding and writing the params shards.

Usage: python mlc_np_convert.py <args for mlc_llm convert_weight>
"""
import sys

import numpy as np
import tvm
from mlc_llm.quantization import group_quantization as gq


def _np_quantize(self, weight, axis=-1, output_transpose=False):
    w = weight.numpy()
    if self.model_dtype == "float16":
        w = w.astype(np.float16)
    axis = axis if axis >= 0 else w.ndim + axis
    w = np.moveaxis(w, axis, -1)
    # quantize in row blocks so the 151936-row embedding fits in a few GB of RAM
    lead = w.shape[:-1]
    flat = w.reshape(-1, w.shape[-1])
    parts = [_q_rows(self, flat[i:i + 4096]) for i in range(0, flat.shape[0], 4096)]
    packed = np.concatenate([p[0] for p in parts]).reshape(*lead, -1)
    scale = np.concatenate([p[1] for p in parts]).reshape(*lead, -1)
    packed = np.moveaxis(packed, -1, axis)
    scale = np.moveaxis(scale, -1, axis)
    if output_transpose:
        packed, scale = packed.T, scale.T
    dev = weight.device
    return [tvm.runtime.tensor(np.ascontiguousarray(packed), device=dev),
            tvm.runtime.tensor(np.ascontiguousarray(scale), device=dev)]


def _q_rows(self, w):
    k = w.shape[-1]
    g = self.group_size
    ngroup = -(-k // g)
    pad = ngroup * g - k
    wp = np.pad(w, [(0, 0)] * (w.ndim - 1) + [(0, pad)]) if pad else w
    grouped = wp.reshape(*w.shape[:-1], ngroup, g)
    max_int = np.float16(self.max_int_value)
    # Matches TVM's fp16 lowering bit for bit (checked against the stock
    # mlc-ai/Qwen3-4B-q4f16_1-MLC shards): x/7 becomes x * fp16(1/7), the
    # divide and add stay in fp16, and round() is half away from zero.
    max_abs = np.abs(grouped).max(axis=-1).astype(np.float16)
    scale = (max_abs * (np.float16(1) / max_int)).astype(np.float16)
    safe = np.where(scale == 0, np.float16(1), scale)
    x = ((grouped / safe[..., None]).astype(np.float16) + max_int).astype(np.float32)
    q = np.floor(x + 0.5)
    q = np.clip(q, 0, 2 * self.max_int_value).astype(np.uint32)
    q = q.reshape(*w.shape[:-1], ngroup * g)
    per = self.num_elem_per_storage
    bits = 32 // per
    nstore = self.num_storage_per_group * ngroup
    q = np.pad(q, [(0, 0)] * (q.ndim - 1) + [(0, nstore * per - q.shape[-1])])
    q = q.reshape(*q.shape[:-1], nstore, per)
    shifts = (np.arange(per, dtype=np.uint32) * bits)
    packed = np.bitwise_or.reduce(q << shifts, axis=-1).astype(np.uint32)
    return packed, scale


gq.GroupQuantize.quantize_weight = _np_quantize

if __name__ == "__main__":
    from mlc_llm.cli import convert_weight as cli
    cli.main(sys.argv[1:])
