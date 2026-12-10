"""Prepare standalone PIMony's four SEQ inputs for the Llama v3 matmul reference."""

import json
import struct
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
BINARY = ROOT / "gem5/configs/scratch/progs/llama/llama_pim"
OUTPUT = ROOT / "pimony_aligned/configs/model_configs"
# Allocation order in llama_setup is also the issue order in llama_layer.
SECTIONS = {"qkv": ("wq", "wk", "wv"), "wo": ("wo",), "w1w3": ("w1", "w3"), "w2": ("w2",)}
ROW_BYTES = 262144
MAX_INPUTS = 1024
UNITS = 128


def load_layout(binary):
    nm = subprocess.check_output(["nm", "-n", binary], text=True)
    symbols = {}
    for line in nm.splitlines():
        fields = line.split()
        if len(fields) == 3:
            address, _, name = fields
            symbols[name] = int(address, 16)
    program_headers = subprocess.check_output(["readelf", "-lW", binary], text=True)
    image = binary.read_bytes()

    def initial_value(symbol, fmt):
        address = symbols[symbol]
        for line in program_headers.splitlines():
            fields = line.split()
            if fields[:1] == ["LOAD"]:
                offset, base, _, size = (int(n, 16) for n in fields[1:5])
                if base <= address and address + struct.calcsize(fmt) <= base + size:
                    return struct.unpack_from(fmt, image, offset + address - base)
        raise ValueError(f"{symbol} has no initial data in {binary}")

    shapes = {name: initial_value(name, "<ii") for names in SECTIONS.values() for name in names}
    (gap,) = initial_value("pim_gap", "<i")
    return symbols, shapes, gap


def make_jobs():
    symbols, shapes, gap = load_layout(BINARY)
    heap = symbols["_heap_start"]
    descriptor = symbols["desc"]
    sections = {}
    for section, matrices in SECTIONS.items():
        jobs = []
        for matrix in matrices:
            outputs, inputs = shapes[matrix]
            weight = (heap + ROW_BYTES - 1) // ROW_BYTES * ROW_BYTES
            part_size = ((outputs + UNITS - 1) // UNITS) * ROW_BYTES
            for part, start in enumerate(range(0, inputs, MAX_INPUTS)):
                length = min(inputs - start, MAX_INPUTS)
                jobs.append({
                    "desc": hex(descriptor),
                    "w_base": hex(weight + part * part_size),
                    "v_base": hex(symbols["pimvec"] + part * ROW_BYTES),
                    "out_base": hex(symbols["pimout"] + 2 * part * (outputs + gap)),
                    "outputs": outputs,
                    "dot_steps": length // 16,
                })
                descriptor += 32
            heap = weight + ((inputs + MAX_INPUTS - 1) // MAX_INPUTS) * part_size
        sections[section] = jobs
    return sections


def main():
    sections = make_jobs()
    # Counts from the four sections of the completed Llama dispatch and GEMV runs.
    expected = {"qkv": (9, 3840), "wo": (3, 2304), "w1w3": (6, 12288), "w2": (8, 6144)}
    for section, jobs in sections.items():
        macs = sum((job["outputs"] + UNITS - 1) // UNITS * 32 for job in jobs)
        if (len(jobs), macs) != expected[section]:
            raise ValueError(f"{section}: got {len(jobs)} jobs and {macs} MAC commands")

    OUTPUT.mkdir(parents=True, exist_ok=True)
    for section, jobs in sections.items():
        config = {
            "model_name": f"SEQ_llama_v3_{section}", "model_params_b": 0, "model_vocab_size": 0,
            "model_n_layer": 1, "model_n_head": 0, "model_d_model": 0, "model_d_interm": 0,
            "model_d_head": 0, "precision": "FP16", "input_len": 0, "output_len": 0,
            "TPOT_slo": 10000, "seq_jobs": jobs,
        }
        name = f"seq_llama_{section}.json"
        (OUTPUT / name).write_text(json.dumps(config, indent=2) + "\n")
        print(f"{name}: {len(jobs)} jobs, {expected[section][1]:,} MAC commands")
    print(f"26 jobs, 24,576 MAC commands. Configs in {OUTPUT}")


if __name__ == "__main__":
    main()
