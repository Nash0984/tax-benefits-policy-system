"""Server-sent events for one grounded chat turn (status, tool traces, tokens, result)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

from fastapi.encoders import jsonable_encoder

from policy_system.read_and_change_rules.chat_models import ChatRequest, ChatTurnResponse


class ChatStreamingMixin:
    if TYPE_CHECKING:

        def run_turn(self, req: ChatRequest) -> ChatTurnResponse: ...

    def stream_turn_sse(self, req: ChatRequest) -> Iterator[str]:
        def _sse(event: str, data: dict[str, Any]) -> str:
            return f"event: {event}\ndata: {json.dumps(data)}\n\n"

        yield _sse(
            "status",
            {
                "text": (
                    "Reading attached household case | searching manual | running rules engine"
                    if req.members and req.case
                    else "Searching verified manual | checking active rules"
                )
            },
        )
        turn = self.run_turn(req)
        for tr in turn.tool_traces:
            yield _sse("tool_trace", jsonable_encoder(tr))

        if turn.status == "VERIFIED":
            for p_idx, para in enumerate(turn.answer_paragraphs):
                words = para.split(" ")
                chunk_buf: list[str] = []
                for w in words:
                    chunk_buf.append(w)
                    if len(chunk_buf) >= 4:
                        yield _sse(
                            "token",
                            {"paragraph_index": p_idx, "delta": " ".join(chunk_buf) + " "},
                        )
                        chunk_buf = []
                if chunk_buf:
                    yield _sse(
                        "token",
                        {"paragraph_index": p_idx, "delta": " ".join(chunk_buf)},
                    )

        yield _sse("entailment", jsonable_encoder(turn.entailment_check))
        yield _sse("done", jsonable_encoder(turn))
