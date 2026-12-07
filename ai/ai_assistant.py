"""Hybrid AI precision analysis backend supporting Antigravity CLI, Gemini API, and Clipboard prompt mode."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Optional

from core.correlate_engine import CandidateResult


@dataclass
class AiSettings:
    """Persisted settings for the Hybrid AI panel."""

    mode: str = "antigravity_cli"  # "antigravity_cli", "gemini_api", "clipboard"
    agy_path: str = ""
    api_provider: str = "gemini"   # "gemini", "claude", "openai"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"


@dataclass
class AiRecommendation:
    """Parsed AI recommendation that can be applied directly to Tab 3."""

    raw_text: str
    can_id: Optional[str] = None
    channel: Optional[int] = None
    start_bit: Optional[int] = None
    length_bits: Optional[int] = None
    endian: Optional[str] = None
    signed: Optional[bool] = None
    scale: Optional[float] = None
    offset: Optional[float] = None


def detect_agy_executable(custom_path: str = "") -> Optional[str]:
    """Locate Antigravity CLI (`agy`) if installed on this machine."""
    if custom_path and os.path.isfile(custom_path):
        return custom_path
    found = shutil.which("agy")
    if found:
        return found
    # Common Windows install locations (including official install.ps1 paths)
    candidates = [
        os.path.expandvars(r"%USERPROFILE%\.gemini\bin\agy.exe"),
        os.path.expandvars(r"%LOCALAPPDATA%\agy\bin\agy.exe"),
        os.path.expandvars(r"%USERPROFILE%\.local\bin\agy.exe"),
        os.path.expandvars(r"%USERPROFILE%\.antigravity\bin\agy.exe"),
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\antigravity\agy.exe"),
        os.path.expandvars(r"%LOCALAPPDATA%\antigravity\agy.exe"),
        os.path.expandvars(r"%APPDATA%\npm\agy.cmd"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def install_agy_cli_windows(progress_cb=None) -> str:
    """Download and install Antigravity CLI (`agy`) via PowerShell and return installed path."""
    if progress_cb:
        progress_cb(10, "Antigravity CLI 다운로드 및 설치 중...")
    cmd = "irm https://antigravity.google/cli/install.ps1 | iex"
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if progress_cb:
        progress_cb(90, "Antigravity CLI 설치 경로 확인 중...")
    installed = detect_agy_executable()
    if installed:
        if progress_cb:
            progress_cb(100, "Antigravity CLI 설치 완료")
        return installed
    detail = (proc.stderr or proc.stdout or "").strip()
    raise RuntimeError(
        f"Antigravity CLI 설치 후 실행 파일을 찾지 못했습니다 (종료 코드 {proc.returncode}).\n{detail[:400]}"
    )


def build_analysis_prompt(
    target_name: str,
    driving_memo: str,
    candidates: list[CandidateResult],
    blf_summary_note: str = "",
) -> str:
    """Build a compact, structured prompt sending ONLY candidate summaries (never raw BLF frames)."""
    lines = [
        "당신은 자동차 CAN 리버스 엔지니어링(sbsskill-canre) 전문가입니다.",
        "아래 후보 목록과 사용자의 주행 메모를 종합하여 물리적 타당성이 가장 높은 신호 1개를 판별하고, 오탐(누적 카운터·엔디안 뒤집힘·부호 오류 등) 후보를 지적해 주세요.",
        "",
        f"[목표 신호] {target_name}",
        f"[주행 메모] {driving_memo.strip() or '(별도 메모 없음)'}",
    ]
    if blf_summary_note:
        lines.append(f"[BLF 요약] {blf_summary_note}")

    lines.append("")
    lines.append("[상위 후보 목록]")
    if not candidates:
        lines.append("(아직 상관분석 후보가 없습니다. 주행 메모를 바탕으로 탐색할 송신 주기·비트 폭·검증 전략을 제안해 주세요.)")
    else:
        for idx, c in enumerate(candidates[:10], start=1):
            lines.append(
                f"{idx}. CH{c.channel} {c.can_id} | StartBit={c.start_bit} | Len={c.length_bits}bit | "
                f"{c.endian} | signed={c.signed} | period={c.period_ms}ms | "
                f"r_train={c.r_train} | r_holdout={c.r_holdout} | RMSE={c.rmse_holdout} | "
                f"scale={c.est_scale} | offset={c.est_offset} | 신뢰도={c.confidence}"
            )

    lines.extend(
        [
            "",
            "[응답 형식 — 반드시 준수]",
            "- 서론이나 긴 설명 없이, 사용자 질문에 대한 핵심 답만 번호(1. 2. 3.)로 3개 이하 항목으로 아주 간결하게 작성하세요.",
            "- 각 항목은 1~2문장(45자 이내)으로 짧게 쓰고, 마크다운 기호(#, **, `)는 쓰지 마세요.",
            "- 출력 예시:",
            "1. 엔진 평균 RPM은 541.97 rpm(최소 0, 최대 652 rpm)입니다.",
            "2. 현재 로그는 정차 공회전 구간으로 차속은 0 km/h입니다.",
            "- 실제 추천할 CAN 후보가 있는 경우에만 맨 마지막에 아래 JSON 블록 1개를 덧붙이세요(후보가 없으면 생략):",
            '```json',
            '{"channel": 0, "can_id": "0x000", "start_bit": 0, "length_bits": 16, "endian": "intel", "signed": false, "scale": 1.0, "offset": 0.0}',
            '```',
        ]
    )
    return "\n".join(lines)


def parse_recommendation(raw_text: str) -> AiRecommendation:
    """Extract optional JSON recommendation block from AI text."""
    rec = AiRecommendation(raw_text=raw_text)
    match = re.search(r"```json\s*(\{.*?\})\s*```", raw_text, re.DOTALL)
    if not match:
        match = re.search(r"(\{[^{}]*\"can_id\"[^{}]*\})", raw_text, re.DOTALL)
    if not match:
        return rec
    try:
        obj = json.loads(match.group(1))
        rec.can_id = str(obj.get("can_id")) if obj.get("can_id") is not None else None
        rec.channel = int(obj["channel"]) if "channel" in obj and obj["channel"] is not None else None
        rec.start_bit = int(obj["start_bit"]) if "start_bit" in obj and obj["start_bit"] is not None else None
        rec.length_bits = int(obj["length_bits"]) if "length_bits" in obj and obj["length_bits"] is not None else None
        if obj.get("endian") in ("intel", "motorola"):
            rec.endian = obj["endian"]
        if "signed" in obj:
            rec.signed = bool(obj["signed"])
        if "scale" in obj and obj["scale"] is not None:
            rec.scale = float(obj["scale"])
        if "offset" in obj and obj["offset"] is not None:
            rec.offset = float(obj["offset"])
    except Exception:
        pass
    return rec


def run_ai_analysis(
    settings: AiSettings,
    prompt: str,
    timeout_s: int = 90,
) -> AiRecommendation:
    """Execute AI analysis via configured channel (Antigravity CLI, Gemini API, or Clipboard)."""
    if settings.mode == "clipboard":
        return AiRecommendation(
            raw_text=(
                "[프롬프트 자동 복사 모드]\n"
                "아래 요약 프롬프트가 클립보드에 복사되었습니다. Antigravity 채팅창이나 사내 AI 도구에 붙여넣어 분석하세요.\n\n"
                + prompt
            )
        )

    if settings.mode in ("gemini_api", "api"):
        api_key = settings.gemini_api_key.strip()
        provider = (settings.api_provider or "gemini").strip().lower()
        if not api_key:
            raise ValueError("API 키가 설정되지 않았습니다. 상단 [환경설정]에서 제품/모델과 API 키를 입력해 주세요.")

        if provider == "claude":
            model = settings.gemini_model.strip() or "claude-opus-4-20250514"
            url = "https://api.anthropic.com/v1/messages"
            payload = json.dumps(
                {
                    "model": model,
                    "max_tokens": 2048,
                    "messages": [{"role": "user", "content": prompt}],
                }
            ).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="ignore")
                raise RuntimeError(f"Claude API 오류 (HTTP {exc.code}): {detail[:300]}") from exc
            except Exception as exc:
                raise RuntimeError(f"Claude API 네트워크 호출 실패: {exc}") from exc
            try:
                text = "".join(b.get("text", "") for b in body.get("content", []) if b.get("type") == "text")
            except Exception as exc:
                raise RuntimeError(f"Claude API 응답 파싱 실패: {body}") from exc
            return parse_recommendation(text)

        if provider == "openai":
            model = settings.gemini_model.strip() or "gpt-4o"
            url = "https://api.openai.com/v1/chat/completions"
            payload = json.dumps(
                {
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                }
            ).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {api_key}",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="ignore")
                raise RuntimeError(f"OpenAI API 오류 (HTTP {exc.code}): {detail[:300]}") from exc
            except Exception as exc:
                raise RuntimeError(f"OpenAI API 네트워크 호출 실패: {exc}") from exc
            try:
                text = body["choices"][0]["message"]["content"]
            except Exception as exc:
                raise RuntimeError(f"OpenAI API 응답 파싱 실패: {body}") from exc
            return parse_recommendation(text)

        # Default provider: Gemini (Google)
        model = settings.gemini_model.strip() or "gemini-2.5-flash"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        payload = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="ignore")
            raise RuntimeError(f"Gemini API 오류 (HTTP {exc.code}): {detail[:300]}") from exc
        except Exception as exc:
            raise RuntimeError(f"Gemini API 네트워크 호출 실패: {exc}") from exc

        try:
            text = body["candidates"][0]["content"]["parts"][0]["text"]
        except Exception as exc:
            raise RuntimeError(f"Gemini API 응답 파싱 실패: {body}") from exc
        return parse_recommendation(text)

    # Default: Antigravity CLI (`agy`)
    agy_bin = detect_agy_executable(settings.agy_path)
    if not agy_bin:
        raise RuntimeError(
            "이 PC에서 Antigravity CLI(agy)를 찾을 수 없습니다.\n"
            "상단 [환경설정]에서:\n"
            "• agy.exe 경로를 직접 지정하거나,\n"
            "• [외부 AI API 키] 또는 [프롬프트 자동 복사] 모드로 전환해 사용해 주세요."
        )

    try:
        proc = subprocess.run(
            [agy_bin, "-p", prompt, "--disable-slash-commands", "--print-timeout", f"{timeout_s}s"],
            stdin=subprocess.DEVNULL,
            cwd=tempfile.gettempdir(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s + 5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Antigravity CLI 응답 시간이 초과되었습니다 ({timeout_s}초).") from exc
    except Exception as exc:
        raise RuntimeError(f"Antigravity CLI 실행 실패: {exc}") from exc

    output = (proc.stdout or "").strip() or (proc.stderr or "").strip()
    if proc.returncode != 0 and not output:
        raise RuntimeError(f"Antigravity CLI가 오류 코드 {proc.returncode}로 종료되었습니다.")
    return parse_recommendation(output)
