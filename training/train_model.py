"""Run the verified MOSS trainer with an activation policy suited to the Pod."""
import importlib
import sys
from pathlib import Path

from common import read_json


RETRY_WITH_CHECKPOINTING = 78


def run(trainer, recipe, cuda):
    free_bytes, _ = cuda.mem_get_info()
    # Restrict the initial trial to single-image, standard-size jobs on large GPUs.
    # Real peak memory also depends on bucket shape, caption length and rank.
    if free_bytes < 64 * 2**30 or recipe["batch_size"] != 1 or recipe["resolution"] > 1024:
        print("Activation checkpointing: ON (memory-saving mode)", flush=True)
        trainer.train_mossimage()
        return

    attach_adapter = trainer.get_peft_model

    def attach_without_recomputation(transformer, *args, **kwargs):
        # The pinned trainer enables checkpointing immediately before attaching LoRA.
        transformer.disable_gradient_checkpointing()
        model = attach_adapter(transformer, *args, **kwargs)
        if transformer.is_gradient_checkpointing:
            raise RuntimeError("Activation checkpointing is still enabled after attaching the LoRA")
        print(f"Activation checkpointing: OFF ({free_bytes / 2**30:.1f} GiB free at launch)", flush=True)
        return model

    trainer.get_peft_model = attach_without_recomputation
    try:
        trainer.train_mossimage()
    except cuda.OutOfMemoryError as error:
        print(f"CUDA out of memory with activation checkpointing OFF: {error}", flush=True)
        raise SystemExit(RETRY_WITH_CHECKPOINTING) from error
    finally:
        trainer.get_peft_model = attach_adapter


if __name__ == "__main__":
    import torch
    job_dir = Path.cwd()
    sys.path.insert(0, str(job_dir / "scripts"))
    trainer = importlib.import_module("2_train_lora_mossimage")
    run(trainer, read_json(job_dir / "job.json")["recipe"], torch.cuda)
