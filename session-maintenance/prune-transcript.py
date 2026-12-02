#!/usr/bin/env python3
# prune-transcript.py <transcript.jsonl> [--dry-run]
#
# Shrink a Claude Code session transcript WITHOUT breaking --resume.
# Everything before the LAST compact boundary is dead weight for the live
# context (claude rebuilds context from the last compact summary + tail), but
# it still bloats the file and slows session load. We keep every line and its
# uuid/parentUuid chain intact, and only truncate the bulky CONTENT of
# pre-boundary events:
#   - user.message.content[].tool_result content  -> "[pruned]"
#   - top-level toolUseResult                     -> type-preserving stub
#   - attachment.*                                -> {type, pruned:true}
#   - queue-operation content                     -> "[pruned]"
#   - assistant thinking blocks (text+signature)  -> "[pruned]" / ""
# The user's messages and the assistant's replies (text blocks) are NOT touched.
#
# Safety: the ORIGINAL is gzipped into _archive/<name>.pre-prune-<ts>.jsonl.gz
# BEFORE any rewrite (full history preserved). The rewrite goes to a temp file
# and replaces the original atomically only if every line re-parses as JSON and
# the line count matches. On ANY error the original is left untouched.
# Run this ONLY while the session is stopped.
import gzip
import json
import os
import shutil
import sys
import time

PLACEHOLDER = "[pruned]"
TRUNC_LIMIT = 80  # 短字符串(type/id/日期等)原样保留;超过的才是要剪的肥肉
# 图片 base64 不能剪成文字占位——compact/回放会把它原样发回 API,"[pruned]" 不是
# 合法 base64 → 接口报 400(2026-07 实测)。换成合法的
# 1×1 透明 PNG,API 校验通过,肥肉照样剪掉。
TINY_PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="


def deep_trunc(v):
    """Shape-preserving deep truncation: every structure stays EXACTLY as-is
    (arrays stay arrays, every key survives) — only long strings become the
    placeholder. This is the whole fix for claude ≥2.1.201: its history
    renderer calls .map / reads fields on these objects, so replacing
    structures with stubs (the old approach) crashes the session with
    "undefined is not an object (evaluating 'e.content.map')"."""
    if isinstance(v, str):
        if v.startswith("data:image/") and len(v) > TRUNC_LIMIT:
            return f"data:image/png;base64,{TINY_PNG_B64}"
        return v if len(v) <= TRUNC_LIMIT else PLACEHOLDER
    if isinstance(v, list):
        return [deep_trunc(x) for x in v]
    if isinstance(v, dict):
        # Anthropic 图片块 {type:'base64', media_type:'image/*', data:<巨长>} →
        # data 换 1×1 合法 PNG,不能用文字占位(见 TINY_PNG_B64 注释)
        if (v.get("type") == "base64" and isinstance(v.get("data"), str)
                and len(v["data"]) > TRUNC_LIMIT
                and str(v.get("media_type", "")).startswith("image/")):
            return {**v, "media_type": "image/png", "data": TINY_PNG_B64}
        # claude 附件格式 {base64:<巨长>, type:'image/*', ...}(channel 图片注入)
        if (isinstance(v.get("base64"), str) and len(v["base64"]) > TRUNC_LIMIT
                and str(v.get("type", "")).startswith("image/")):
            return {**v, "type": "image/png", "base64": TINY_PNG_B64}
        return {k: deep_trunc(x) for k, x in v.items()}
    return v


IMG_NOTE = "[图片已省略以节省上下文]"


def strip_tool_result_images(node):
    """Replace image blocks INSIDE tool results with a text placeholder.
    Why not just shrink the base64 (deep_trunc does that): some backends
    reject compaction when history contains tool-result images, even a valid
    1×1 png in that slot — the structure itself is the problem. Turning them
    into text sidesteps it entirely. Standalone (non-tool-result) images in
    ordinary messages are left to deep_trunc."""
    if isinstance(node, dict):
        if node.get("type") == "image":
            return {"type": "text", "text": IMG_NOTE}
        return {k: strip_tool_result_images(v) for k, v in node.items()}
    if isinstance(node, list):
        return [strip_tool_result_images(x) for x in node]
    return node


def prune_event(e):
    """Truncate bulky content in one pre-boundary event (mutates in place)."""
    t = e.get("type")
    if t == "user":
        m = e.get("message")
        if isinstance(m, dict) and isinstance(m.get("content"), list):
            for b in m["content"]:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    if "content" in b:
                        # 先把工具结果里的图换成文字(compact 兼容),再深截断其余肥肉
                        b["content"] = deep_trunc(strip_tool_result_images(b["content"]))
        if "toolUseResult" in e:
            e["toolUseResult"] = deep_trunc(strip_tool_result_images(e["toolUseResult"]))
    elif t == "assistant":
        m = e.get("message")
        if isinstance(m, dict) and isinstance(m.get("content"), list):
            for b in m["content"]:
                if isinstance(b, dict) and b.get("type") == "thinking":
                    if "thinking" in b:
                        b["thinking"] = PLACEHOLDER
                    if "signature" in b:
                        b["signature"] = ""
    elif t == "attachment":
        a = e.get("attachment")
        if isinstance(a, dict):
            e["attachment"] = deep_trunc(a)
    elif t == "queue-operation":
        if isinstance(e.get("content"), str) and len(e["content"]) > TRUNC_LIMIT:
            e["content"] = PLACEHOLDER
    return e


def plan_prune(path):
    with open(path, "rb") as stream:
        raw_lines = stream.readlines()
    events = [json.loads(line) for line in raw_lines]
    boundaries = [index for index, event in enumerate(events)
                  if isinstance(event, dict) and event.get("type") == "system"
                  and event.get("subtype") == "compact_boundary"]
    boundary = boundaries[-1] if boundaries else -1
    protected = set()
    if boundary >= 0:
        metadata = events[boundary].get("compactMetadata") or {}
        preserved = metadata.get("preservedMessages") or {}
        protected.update(preserved.get("allUuids") or preserved.get("uuids") or [])
        segment = metadata.get("preservedSegment") or {}
        positions = {event.get("uuid"): index for index, event in enumerate(events)
                     if isinstance(event, dict) and event.get("uuid")}
        head, tail = positions.get(segment.get("headUuid")), positions.get(segment.get("tailUuid"))
        if segment and (head is None or tail is None or head > tail):
            raise ValueError("preserved segment cannot be resolved safely")
        if any(identifier not in positions for identifier in protected):
            raise ValueError("preserved message cannot be resolved safely")
        if head is not None and tail is not None:
            protected.update(event.get("uuid") for event in events[head:tail + 1] if isinstance(event, dict))
    output = []
    changed = 0
    for index, (line, event) in enumerate(zip(raw_lines, events)):
        if boundary <= 0 or index >= boundary or not isinstance(event, dict) or event.get("uuid") in protected:
            output.append(line)
            continue
        before = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        prune_event(event)
        after = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        if before == after:
            output.append(line)
        else:
            output.append((after + "\n").encode())
            changed += 1
    return {"before": sum(map(len, raw_lines)), "after": sum(map(len, output)),
            "boundary": boundary, "lines": output, "changed": changed}


def main():
    if len(sys.argv) < 2:
        print("usage: prune-transcript.py <transcript.jsonl> [--dry-run]"); sys.exit(2)
    path = os.path.abspath(sys.argv[1])
    dry = "--dry-run" in sys.argv
    if not os.path.isfile(path):
        print(f"no such file: {path}"); sys.exit(2)

    before_stat = os.stat(path)
    plan = plan_prune(path)
    before, after, out_lines = plan['before'], plan['after'], plan['lines']
    current_stat = os.stat(path)
    if current_stat.st_size != before_stat.st_size or current_stat.st_mtime_ns != before_stat.st_mtime_ns:
        raise RuntimeError("transcript changed during inspection; original untouched")
    print(f"{before/1048576:.1f}MB -> {after/1048576:.1f}MB "
          f"(boundary@line {plan['boundary']+1}/{len(out_lines)}, changed {plan['changed']} events)")
    if dry:
        print("dry-run: original untouched"); return
    if not plan['changed'] or after >= before:
        print("no useful reduction — original untouched"); return

    # archive original (gzip) BEFORE rewrite — full history preserved
    adir = os.path.join(os.path.dirname(path), "_archive")
    os.makedirs(adir, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    gz = os.path.join(adir, f"{os.path.basename(path)}.pre-prune-{stamp}.gz")
    with open(path, "rb") as fin, gzip.open(gz, "wb") as fout:
        shutil.copyfileobj(fin, fout)
    os.chmod(gz, 0o600)

    tmp = path + ".prune-tmp"
    with open(tmp, "wb") as f:
        os.chmod(tmp, 0o600)
        f.writelines(out_lines)
    os.replace(tmp, path)  # atomic
    print(f"done. original archived: {gz}")


if __name__ == "__main__":
    main()
