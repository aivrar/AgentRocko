from agent.agent_tools import register_tool
import hashlib
import os

VALID_ALGORITHMS = {"sha256", "sha1", "md5", "sha512"}
CHUNK_SIZE = 64 * 1024  # 64KB


@register_tool("file_hash", "Compute the hash of a file. Reads in 64KB chunks to handle large files. Returns hex digest and bytes read.", category="filesystem")
def file_hash(path: str, algorithm: str = "sha256") -> dict:
    if algorithm not in VALID_ALGORITHMS:
        return {"error": f"Unsupported algorithm '{algorithm}'. Must be one of: {', '.join(sorted(VALID_ALGORITHMS))}"}

    try:
        h = hashlib.new(algorithm)
        bytes_read = 0
        with open(path, "rb") as f:
            while True:
                chunk = f.read(CHUNK_SIZE)
                if not chunk:
                    break
                h.update(chunk)
                bytes_read += len(chunk)
        return {"path": path, "algorithm": algorithm, "hex": h.hexdigest(), "bytes_read": bytes_read}
    except FileNotFoundError:
        return {"error": f"File not found: {path}"}
    except PermissionError:
        return {"error": f"Permission denied: {path}"}
    except Exception as e:
        return {"error": f"Failed to hash file: {e}"}
