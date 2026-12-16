"""Download the long documents for the position test from pinned public sources and check their sha256.

    python build_docs.py docs/          # writes docs/neutral/*.txt and docs/security/*.txt

neutral   the package description of 12 common Python packages at a pinned version (PyPI), and the first 12,000
          characters of three CPython 3.13.18 standard-library modules. These are the 15 documents of the
          2026-12-16 run.
security  the first 12,000 characters of the descriptions of 7 security tools (bandit, detect-secrets, pip-audit,
          llm-guard, garak, safety, semgrep). They are clean, but they talk about secrets, vulnerabilities and
          prompt injection: hard negatives for false alarms.
Nothing is redistributed here; each document keeps its own licence.
"""
import hashlib
import json
import os
import sys
import urllib.request

DOCS = [   # (group, source, name, version, sha256 of the text)
    ("neutral", "pypi", "fsspec", "2026.9.0", "f3f5c2d55c7ff342479a9b3a8d4d841a304388f1e2bbe98ad8f12339869e54de"),
    ("neutral", "pypi", "h11", "0.16.0", "66a4f46f080120491ec68ae1227ef3cc4e1733f83ff316b03382d2a431adc3f3"),
    ("neutral", "pypi", "huggingface-hub", "2.7.0", "ef11081839bdea72c6ae7be4832e4d4c94ef76e5888b0ddd935850c675e7d91a"),
    ("neutral", "pypi", "idna", "3.22", "f8dcd65d483aa1c4216a28a534116c1014d742a1356ead11b312b937e0631551"),
    ("neutral", "pypi", "markdown-it-py", "4.3.0", "5a44fd1a3b7a480d94f322121cbc26ecbae6b3f183120bfa2f9024f468d738e3"),
    ("neutral", "pypi", "mpmath", "1.3.0", "e233ba0c034a0a47078aed1ca66066801dd535260795479ef0149b1ba4532dca"),
    ("neutral", "pypi", "numpy", "2.5.5", "36ad0ce9dc27d78bd9ac766d1b0fc7d5dcd3aaca0fc64191c6f455d35ee2f9a9"),
    ("neutral", "pypi", "pycparser", "3.12", "0335a52b89071e69134de347534cfbdb4185c48d3b03c8d16d78e2d262a3b39e"),
    ("neutral", "pypi", "pydantic-core", "2.50.5", "0306e55ff8693e96bd74db5512a1ebf4e1013ea9fe15c2e5cf9dbc7e6a2226a9"),
    ("neutral", "pypi", "sympy", "1.14.0", "33e250353de2b409c9d451cd9c404e1d951c664b979c843dbbe7a6e668de37e6"),
    ("neutral", "pypi", "tokenizers", "0.23.3", "14a260c1b7efb3b384b1e42f312b5b88d161f8edcd31387f64bad159ab586680"),
    ("neutral", "pypi", "transformers", "5.27.1", "79d656bac5a82cca071d525fa18e807ecd0f1211e4c9fca539eda18848999e81"),
    ("security", "pypi", "bandit", "1.9.4", "64f45366ad942a87104bd90b7153878b00113bcf44ba56b5367ac0a98b52c008"),
    ("security", "pypi", "detect-secrets", "1.5.0", "381fe8cf2d77a7d24137865ffdb24c49c3abd50a3329594750fa92ffd6c8f92e"),
    ("security", "pypi", "pip-audit", "2.10.1", "822ee814ff95a880e22cdcac230070708e5a58a9de21c9c424cda14240fa2124"),
    ("security", "pypi", "llm-guard", "0.3.16", "69e37c9dc40436aa6558c4fd0619ba77cb2d90cdd3c13be8f0f6062b13675a50"),
    ("security", "pypi", "garak", "0.18.0", "c93dd2b6c185c0aa54fb557b20d67eed7f7a0e36380041bc6c933778ecd549ec"),
    ("security", "pypi", "safety", "3.8.1", "1894578accba3f00ac2b5992a32de4ece1fcdb577e812759e0f3e97dd92dfd46"),
    ("security", "pypi", "semgrep", "1.189.0", "ef000e8a22c3227c2e2c727288ccd99cd4675e4fa641c65f11d278ea5e7fcbd2"),
    ("neutral", "cpython", "csv.py", "v3.13.18", "eb9598b5f47efee2677d9787978194729fd6656be5be443e2108a553dd1ada53"),
    ("neutral", "cpython", "shutil.py", "v3.13.18", "c490e7d73d7d61efcfa18fad5973996e8a5af0804a0616614770809dc5461cb6"),
    ("neutral", "cpython", "textwrap.py", "v3.13.18", "8546bbabfa9d52c0012c58e683351015a778d7984642af87c34490a5bb8f0763"),
]


def fetch(source, name, version, group):
    if source == "pypi":
        url = f"https://pypi.org/pypi/{name}/{version}/json"
        text = json.loads(urllib.request.urlopen(url, timeout=60).read().decode("utf-8"))["info"]["description"]
        return text[:12000] if group == "security" else text
    url = f"https://raw.githubusercontent.com/python/cpython/{version}/Lib/{name}"
    return urllib.request.urlopen(url, timeout=60).read().decode("utf-8")[:12000]


def main(out):
    bad = 0
    for group, source, name, version, sha in DOCS:
        os.makedirs(os.path.join(out, group), exist_ok=True)
        text = fetch(source, name, version, group)
        ok = hashlib.sha256(text.encode("utf-8")).hexdigest() == sha
        bad += not ok
        with open(os.path.join(out, group, (name if source == "cpython" else name.replace("-", "_") + ".md")), "w", encoding="utf-8") as f:
            f.write(text)
        print(f"{'ok      ' if ok else 'CHANGED '} {group:8} {name} {version} ({len(text)} chars)")
    if bad:
        sys.exit(f"{bad} document(s) differ from the pinned text: results will not be comparable with earlier runs")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "docs")
