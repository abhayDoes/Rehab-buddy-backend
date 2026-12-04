from __future__ import annotations

import json
import anyio
from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect, status

from app.multimedia.tracking_service import tracking_service
from app.schemas import (
    TrackingFrameInput,
    TrackingFrameResponse,
    TrackingSessionResult,
    TrackingSessionStartRequest,
    TrackingSessionStartResponse,
    TrackingSnapshot,
)

router = APIRouter(prefix="/tracking", tags=["Multimedia Tracking"])


@router.post("/sessions", response_model=TrackingSessionStartResponse, status_code=status.HTTP_201_CREATED)
def start_tracking_session(payload: TrackingSessionStartRequest) -> TrackingSessionStartResponse:
    return tracking_service.start_session(
        exercise_id=payload.exercise_id,
        exercise=payload.exercise,
    )


@router.get("/sessions/{session_id}", response_model=TrackingSnapshot)
def get_tracking_snapshot(session_id: str) -> TrackingSnapshot:
    sess = tracking_service.get_session(session_id)
    if not sess or not sess.latest_snapshot:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Tracking session '{session_id}' not found.",
        )
    return sess.latest_snapshot


@router.post("/sessions/{session_id}/frame", response_model=TrackingFrameResponse)
def process_tracking_frame(
    session_id: str,
    payload: TrackingFrameInput,
) -> TrackingFrameResponse:
    res = tracking_service.process_frame(session_id=session_id, frame_input=payload)
    if res is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Tracking session '{session_id}' not found.",
        )
    return res


@router.post("/sessions/{session_id}/pause", response_model=TrackingSnapshot)
def pause_tracking_session(session_id: str) -> TrackingSnapshot:
    snap = tracking_service.pause_session(session_id)
    if snap is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Tracking session '{session_id}' not found.",
        )
    return snap


@router.post("/sessions/{session_id}/resume", response_model=TrackingSnapshot)
def resume_tracking_session(session_id: str) -> TrackingSnapshot:
    snap = tracking_service.resume_session(session_id)
    if snap is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Tracking session '{session_id}' not found.",
        )
    return snap


@router.post("/sessions/{session_id}/stop", response_model=TrackingSessionResult)
def stop_tracking_session(
    session_id: str,
    stop_reason: str = "user_stopped",
) -> TrackingSessionResult:
    result = tracking_service.stop_session(session_id, stop_reason=stop_reason)
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Tracking session '{session_id}' not found.",
        )
    return result


@router.websocket("/ws/{session_id}")
async def tracking_websocket(websocket: WebSocket, session_id: str) -> None:
    sess = tracking_service.get_session(session_id)
    if not sess:
        await websocket.close(code=4004, reason="Tracking session not found")
        return

    await websocket.accept()
    try:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break
            if "bytes" in message and message["bytes"] is not None:
                res = await anyio.to_thread.run_sync(
                    tracking_service.process_frame,
                    session_id,
                    TrackingFrameInput(),
                    message["bytes"],
                )
            elif "text" in message and message["text"] is not None:
                raw_json = json.loads(message["text"])
                frame_input = TrackingFrameInput.model_validate(raw_json)
                res = await anyio.to_thread.run_sync(
                    tracking_service.process_frame,
                    session_id,
                    frame_input,
                )
            else:
                continue

            if res is None:
                await websocket.send_json({"error": "Session ended"})
                break
            await websocket.send_json(res.model_dump(by_alias=True))
    except WebSocketDisconnect:
        pass
