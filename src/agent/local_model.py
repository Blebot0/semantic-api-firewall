"""Optional localhost generation server backed by a local Transformers model."""

import os
import threading
import uuid
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field

DEFAULT_MODEL = "Qwen/Qwen2.5-1.5B-Instruct"


class Message(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str
    messages: list[Message] = Field(min_length=1)
    max_tokens: int = Field(default=256, ge=1, le=1024)
    temperature: Literal[0] = 0
    stream: Literal[False] = False


class LocalEngine:
    def __init__(self):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.torch = torch
        self.name = os.getenv("AGENT_LOCAL_MODEL_NAME", DEFAULT_MODEL)
        source = os.getenv("AGENT_LOCAL_MODEL_PATH", self.name)
        device = os.getenv("AGENT_LOCAL_DEVICE", "auto")
        if device == "auto":
            device = "mps" if torch.backends.mps.is_available() else "cpu"
        self.device = device
        self.tokenizer = AutoTokenizer.from_pretrained(source)
        self.model = (
            AutoModelForCausalLM.from_pretrained(
                source,
                torch_dtype=torch.float16 if device == "mps" else torch.float32,
            )
            .to(device)
            .eval()
        )
        self.lock = threading.Lock()

    def complete(self, messages: list[dict], max_tokens: int) -> tuple[str, str]:
        with self.lock:
            encoded = self.tokenizer.apply_chat_template(
                messages,
                tokenize=True,
                add_generation_prompt=True,
                return_tensors="pt",
                return_dict=True,
            ).to(self.device)
            length = encoded["input_ids"].shape[-1]
            if length + max_tokens > 8192:
                raise HTTPException(
                    status_code=413,
                    detail="Conversation exceeds the local context limit",
                )
            with self.torch.inference_mode():
                output = self.model.generate(
                    **encoded,
                    max_new_tokens=max_tokens,
                    do_sample=False,
                    pad_token_id=self.tokenizer.eos_token_id,
                )
            generated = output[0, length:]
            content = self.tokenizer.decode(generated, skip_special_tokens=True).strip()
            eos = self.model.generation_config.eos_token_id
            eos = eos if isinstance(eos, list) else [eos]
            finish = (
                "stop" if len(generated) and int(generated[-1]) in eos else "length"
            )
            return content, finish


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.engine = LocalEngine()
    yield


app = FastAPI(title="Local Agent Generation Model", lifespan=lifespan)


@app.get("/health")
def health():
    engine = app.state.engine
    return {
        "status": "ok",
        "mode": "model",
        "model": engine.name,
        "device": engine.device,
    }


@app.post("/v1/chat/completions")
def chat(body: ChatRequest):
    engine = app.state.engine
    if body.model != engine.name:
        raise HTTPException(status_code=400, detail="Requested model is not loaded")
    content, finish = engine.complete(
        [m.model_dump() for m in body.messages], body.max_tokens
    )
    return {
        "id": str(uuid.uuid4()),
        "object": "chat.completion",
        "model": engine.name,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": finish,
            }
        ],
    }
