"""Model comparison tool: A/B test models across fleet endpoints.
Sends the same prompt to multiple ports, compares latency and quality."""
import json
import logging
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from agent.agent_tools import register_tool
from agent.agent_model import get_cached_client

log = logging.getLogger("bridge.tools.model_compare")

# Phase 9.3: client cache is now shared across tools via
# agent.agent_model.get_cached_client — port-keyed, timeout applied via the
# client's ``timeout`` attribute per-call. Env cap: TQ_MODEL_CLIENT_CACHE
# (legacy TQ_MODEL_COMPARE_CLIENT_CACHE is honored for backward compat).
#
#   TQ_MODEL_COMPARE_MAX_PORTS — max ports per compare_models call
#                                (default 5).
_MAX_COMPARE_PORTS = int(os.environ.get("TQ_MODEL_COMPARE_MAX_PORTS", "5"))


def _query_port(port, messages, timeout=60):
    """Query a single port. Returns dict with result or error."""
    t0 = time.perf_counter()
    try:
        client = get_cached_client(port)
        # (bug: shared-client timeout race — audit 2026-04-19.
        # chat(timeout=) is the Phase 12 kwarg that plumbs the override
        # per call without mutating the shared cached client.)
        response = client.chat(messages, timeout=max(1, int(timeout)))
        elapsed = (time.perf_counter() - t0) * 1000
        content = response.get("content", "")
        usage = response.get("usage", {})
        comp_tokens = usage.get("completion_tokens", 0)
        tps = comp_tokens / (elapsed / 1000) if elapsed > 0 and comp_tokens > 0 else 0
        return {
            "port": port,
            "latency_ms": round(elapsed),
            "response_length": len(content),
            "prompt_tokens": usage.get("prompt_tokens", 0),
            "completion_tokens": comp_tokens,
            "tokens_per_second": round(tps, 1),
            "content": content,
            "error": None,
        }
    except Exception as e:
        elapsed = (time.perf_counter() - t0) * 1000
        return {
            "port": port,
            "latency_ms": round(elapsed),
            "response_length": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "tokens_per_second": 0,
            "content": "",
            "error": str(e),
        }


@register_tool(
    "compare_models",
    "A/B test models across fleet endpoints. Sends the same prompt to multiple ports "
    "and compares response latency, throughput, and content. "
    "ports_json: JSON array of port numbers, e.g. '[8080, 8081]'. "
    "prompt: the test prompt. system: optional system prompt. "
    "judge_port: port of a model to judge quality (0 = skip judging). "
    "timeout: per-port HTTP timeout (default 60). "
    "judge_timeout: timeout for the judge call (default = timeout). "
    "structured=True returns a dict instead of the default markdown.",
    category="model",
    parallel_safe=True,
)
def compare_models(prompt: str, ports_json: str, system: str = "",
                   judge_port: int = 0, timeout: int = 60,
                   judge_timeout: int = 0, structured: bool = False) -> str:
    """Phase 7.7: added ``timeout`` / ``judge_timeout`` / ``structured``
    kwargs. ``judge_timeout`` defaults to the worker ``timeout`` (60s)
    when unset, unifying the previous hardcoded 30s judge-only limit
    that caused a common failure mode: a large judge model finished
    responses just past the 30s threshold while the workers were still
    happily streaming under their own 60s limit."""
    try:
        ports = json.loads(ports_json) if isinstance(ports_json, str) else ports_json
    except json.JSONDecodeError as e:
        return json.dumps({"error": f"Invalid ports_json: {e}"})

    if not isinstance(ports, list) or len(ports) < 2:
        return json.dumps({"error": "Provide at least 2 ports to compare"})
    if len(ports) > _MAX_COMPARE_PORTS:
        return json.dumps(
            {"error": f"Maximum {_MAX_COMPARE_PORTS} ports per comparison"}
        )

    ports = [int(p) for p in ports]
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    # Look up model names from fleet registry
    model_names = {}
    try:
        from agent.agent_router import fleet
        for p in ports:
            ep = fleet.get(p)
            if ep:
                model_names[p] = ep.model_name
    except Exception:
        pass

    # Query all ports in parallel
    log.info("COMPARE starting: ports=%s prompt=%s", ports, prompt[:80])
    t0 = time.perf_counter()
    results = {}

    # CRS-05: explicit teardown with wait=False/cancel_futures so a hung
    # port query can't block pool shutdown (the `with` form calls
    # shutdown(wait=True) on __exit__).
    pool = ThreadPoolExecutor(max_workers=len(ports))
    try:
        futures = {
            pool.submit(_query_port, p, messages, timeout): p for p in ports
        }
        # Allow each future its own timeout + a small margin for pool overhead.
        for fut in as_completed(futures, timeout=timeout + 10):
            try:
                result = fut.result(timeout=timeout + 5)
                results[result["port"]] = result
            except Exception as e:
                p = futures[fut]
                results[p] = {"port": p, "error": str(e), "latency_ms": 0,
                              "response_length": 0, "tokens_per_second": 0,
                              "content": "", "prompt_tokens": 0, "completion_tokens": 0}
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    total_ms = (time.perf_counter() - t0) * 1000

    # Optional: LLM judge scores quality
    judge_scores = {}
    judge_error = None
    effective_judge_timeout = judge_timeout if judge_timeout > 0 else timeout
    if judge_port and judge_port > 0:
        try:
            responses_text = ""
            for p in ports:
                r = results.get(p, {})
                if r.get("error"):
                    responses_text += f"\n[Port {p}]: ERROR — {r['error']}\n"
                else:
                    preview = r.get("content", "")[:800]
                    responses_text += f"\n[Port {p}]:\n{preview}\n"

            judge_prompt = (
                f"You are a response quality judge. The user asked: \"{prompt[:300]}\"\n\n"
                f"Here are the responses from different models:{responses_text}\n"
                f"Rate each response on a 1-10 scale for accuracy, helpfulness, and coherence. "
                f"Reply with JSON only: {{\"port_NUMBER\": {{\"score\": N, \"reason\": \"...\"}}}}"
            )
            # Phase 7.7: judge_timeout defaults to worker timeout so the
            # judge doesn't have a stricter deadline than the samples it
            # grades; callers can pass a shorter one explicitly.
            judge_client = get_cached_client(judge_port)
            # (bug: shared-client timeout race — audit 2026-04-19.
            # chat(timeout=) plumbs the override per-call.)
            judge_resp = judge_client.chat(
                [{"role": "system", "content": "You are a response quality judge. Reply with valid JSON only."},
                 {"role": "user", "content": judge_prompt}],
                max_tokens=512, temperature=0.2,
                timeout=max(1, int(effective_judge_timeout)),
            )
            judge_content = judge_resp.get("content", "").strip()
            # Extract JSON from response (handle markdown fences)
            if "```" in judge_content:
                match = re.search(r'```(?:json)?\s*\n?(.*?)```', judge_content, re.DOTALL)
                if match:
                    judge_content = match.group(1).strip()
            # Phase 7.7: a parse failure used to silently drop the score
            # dict. Now we record the raw text and an error code so the
            # caller can see that judging ran but didn't produce a usable
            # verdict.
            try:
                judge_scores = json.loads(judge_content)
            except json.JSONDecodeError as pe:
                judge_error = {
                    "parse_error": str(pe),
                    "raw": judge_content[:500],
                }
                log.warning("COMPARE judge parse failed: %s", pe)
            log.info("COMPARE judge scores: %s", judge_scores)
        except Exception as e:
            judge_error = {"exception": str(e), "exception_type": type(e).__name__}
            log.warning("COMPARE judge failed: %s", e)

    # Format output
    lines = [f"Model Comparison ({len(ports)} endpoints, {round(total_ms)}ms total)"]
    lines.append(f"Prompt: \"{prompt[:100]}{'...' if len(prompt) > 100 else ''}\"")
    lines.append("")

    # Sort by latency (fastest first)
    sorted_ports = sorted(ports, key=lambda p: results.get(p, {}).get("latency_ms", 99999))

    for rank, p in enumerate(sorted_ports, 1):
        r = results.get(p, {})
        model = model_names.get(p, "unknown")
        if r.get("error"):
            lines.append(f"  #{rank} Port {p} ({model}): ERROR — {r['error']}")
            continue

        score_str = ""
        port_key = f"port_{p}"
        if port_key in judge_scores:
            js = judge_scores[port_key]
            score_str = f" | quality={js.get('score', '?')}/10"
            if js.get("reason"):
                score_str += f" ({js['reason'][:60]})"

        lines.append(
            f"  #{rank} Port {p} ({model}): "
            f"{r['latency_ms']}ms, {r['tokens_per_second']} tok/s, "
            f"{r['completion_tokens']} tokens, {r['response_length']} chars"
            f"{score_str}"
        )

    # Summary
    valid = [r for r in results.values() if not r.get("error")]
    if valid:
        fastest = min(valid, key=lambda r: r["latency_ms"])
        lines.append(f"\nFastest: port {fastest['port']} ({fastest['latency_ms']}ms)")

        if judge_scores:
            best_port = None
            best_score = -1
            for key, val in judge_scores.items():
                s = val.get("score", 0)
                if s > best_score:
                    best_score = s
                    try:
                        best_port = int(key.replace("port_", ""))
                    except ValueError:
                        pass
            if best_port:
                lines.append(f"Best quality: port {best_port} (score {best_score}/10)")

    # Append response previews
    lines.append("\n--- Response Previews ---")
    for p in sorted_ports:
        r = results.get(p, {})
        if r.get("error"):
            continue
        preview = r.get("content", "")[:400]
        lines.append(f"\n[Port {p}]:\n{preview}")

    log.info("COMPARE done: %d ports [%.0fms]", len(ports), total_ms)
    if structured:
        return json.dumps({
            "ports": ports,
            "model_names": model_names,
            "results": results,
            "judge_scores": judge_scores,
            "judge_error": judge_error,
            "total_ms": round(total_ms),
            "text_summary": "\n".join(lines),
        })
    return "\n".join(lines)
