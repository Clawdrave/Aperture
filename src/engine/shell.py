"""Run and describe shell commands. The checks explain a command. They are not a sandbox."""
import os
import re
import signal
import subprocess
import sys
import tempfile
import time

DEFAULT_SECONDS = 120
MAX_SECONDS = 1800
HEAD, TAIL = 700, 1800       # failures are usually explained at the end of the output

# Always refused, even if the user approves (destroys disks, systems or whole drives).
HARDLINE = [
    (r"\bformat-volume\b|\bclear-disk\b|\binitialize-disk\b|\bdiskpart\b", "disk formatting"),
    (r"\bformat(\.com)?\s+[a-z]:", "drive format"),
    (r"\bmkfs(\.\w+)?\b|\bdd\s+if=.*\bof=/dev/", "raw disk write"),
    (r"\bbcdedit\b|\bvssadmin\s+delete\b|\bcipher\s+/w\b|\breg\s+delete\s+hklm\b", "system configuration damage"),
    (r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:", "fork bomb"),
    (r"\b(stop-computer|restart-computer)\b|\bshutdown(\.exe)?\s+/[srp]\b", "shutdown or restart"),
]
# Allowed only with approval, but highlighted as risky in the approval card.
RISKY = [
    (r"\brobocopy\b.*\s/(mir|purge)\b|\bfind\b.*\s-delete\b|\bdirectory\]::delete\(|\brmtree\(", "deletes files recursively"),
    (r"\bfile\]::delete\(|\bclear-content\b|\bclc\s", "deletes files"),
    (r"\b(iwr|irm|invoke-webrequest|invoke-restmethod|curl|wget|start-bitstransfer|bitsadmin|certutil)\b|\bnet\.webclient\b",
     "downloads from or sends to the network"),
    (r"\biex\b|invoke-expression|\|\s*(sh|bash|pwsh|powershell)\b", "runs code it builds or downloads"),
    (r"\b(powershell|pwsh)(\.exe)?\b.*\s-e(c|n\w*)?\s", "runs encoded code you cannot read here"),
    (r"set-executionpolicy|\breg\s+(add|delete)\b|set-itemproperty\s+.*hk", "changes system settings"),
    (r"git\s+push\b.*(\s-f\b|--force|--delete)|git\s+reset\s+--hard|git\s+clean\s+-[a-z]*f|git\s+branch\s+-d\b"
     r"|git\s+checkout\s+(--\s|\.)|git\s+restore\b|git\s+stash\s+(drop|clear)", "discards git history or changes"),
    (r"\bstart-process\b.*-verb\s+runas|\bsudo\b", "asks for administrator rights"),
]
DELETE = {"remove-item", "ri", "rm", "rmdir", "rd", "del", "erase", "unlink"}
WORDS = re.compile(r"\"[^\"]*\"|'[^']*'|[^\s|(){}]+|\|")
# PowerShell accepts any unambiguous start of -Recurse. Unix flags can be combined, as in -rf.
RECURSE = re.compile(r"^(-r(e(c(u(r(s(e)?)?)?)?)?)?(:\$true)?|-(?=[a-z]*r)[rvfi]+|--recursive|/s)$")
ROOT = re.compile(r"^([~\\/*]|[a-z]:|\$home|\$\{?env:(userprofile|systemdrive|homedrive|homepath|systemroot|windir)\}?|%(userprofile|systemdrive|windir)%"
                  r"|([a-z]:|/[a-z])?[\\/](users|home)([\\/][^\\/*]+)?"
                  r"|([a-z]:|/[a-z])?[\\/](windows|program files( \(x86\))?|programdata|etc|usr))[\\/]*\*?(\.\*)?$")


def deletions(command):
    """Return (deletes, recursive, protected target) for each statement, following pipes."""
    for statement in re.split(r"&&|\|\||[;\n]|(?<!\d)&(?!\d)", command):
        words = [word.strip("\"'") for word in WORDS.findall(statement)]
        names = [re.split(r"[\\/]", word)[-1].removesuffix(".exe") for word in words]
        at = next((i for i, name in enumerate(names) if name in DELETE and (i == 0 or not words[i - 1].startswith("-"))), None)
        if at is None:
            continue
        recursive = any(RECURSE.match(word) for word in words)
        yield recursive, any(ROOT.match(word) for word in words[:at] + words[at + 1:])


def check_command(command):
    """Return why a command is always refused, or the risks to show before approval."""
    low = re.sub(r"[`^](?=\w)", "", command.lower())   # escape characters that only disguise a name
    for pattern, why in HARDLINE:
        if re.search(pattern, low):
            return why, []
    risks = {why for pattern, why in RISKY if re.search(pattern, low)}
    for recursive, protected in deletions(low):
        if recursive and protected:
            return "recursive delete of a drive, home or system folder", []
        risks.add("deletes files recursively" if recursive else "deletes files")
    if "deletes files recursively" in risks:
        risks.discard("deletes files")
    return None, sorted(risks)


def middle_cut(text):
    if len(text) <= HEAD + TAIL:
        return text
    return f"{text[:HEAD]}\n… [{len(text) - HEAD - TAIL} characters cut] …\n{text[-TAIL:]}"


def stop_tree(process):
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True,
                       stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        os.killpg(process.pid, signal.SIGKILL)
    process.wait(timeout=10)


def tail_file(stream, limit=200_000):
    size = stream.seek(0, 2)
    stream.seek(0)
    if size <= limit:
        return stream.read().decode("utf-8", "replace")
    head = stream.read(limit // 4).decode("utf-8", "replace")
    stream.seek(size - limit // 2)
    return head + "\n…\n" + stream.read().decode("utf-8", "replace")


def run(command, folder, seconds, cancelled):
    """Run until it ends, times out or `cancelled` is set. Output goes to files, so nothing can block on a pipe."""
    windows = sys.platform == "win32"
    shell = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command] if windows else ["/bin/bash", "-c", command]
    options = dict(creationflags=subprocess.CREATE_NO_WINDOW) if windows else dict(start_new_session=True)
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        process = subprocess.Popen(shell, cwd=folder, stdin=subprocess.DEVNULL, stdout=out, stderr=err, **options)
        deadline = time.monotonic() + seconds
        ended = None
        while process.poll() is None:
            if cancelled.is_set():
                ended = "Stopped by the user."
            elif time.monotonic() > deadline:
                ended = (f"Stopped after {seconds} seconds. If it needs longer, run it again with a higher "
                         f"timeout_seconds, up to {MAX_SECONDS}.")
            if ended:
                stop_tree(process)
                break
            cancelled.wait(.1)
        result = {"exit_code": process.returncode, "stdout": middle_cut(tail_file(out)), "stderr": middle_cut(tail_file(err))}
    if ended:
        result["error"] = ended
    return result
