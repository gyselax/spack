#!/usr/bin/env python3
"""Generate packages/py_jaxlib/package.py (jaxlib installed from PyPI wheels).

Usage:
    python3 gen_py_jaxlib.py [--since 2025-12-01] [--out package.py]
                             [--spack-max-hip 7=7.14.0,10=10.1.0] [--cache DIR]

The script queries the PyPI JSON API, keeps the jaxlib versions released since
--since, collects the sha256 of every relevant wheel (jaxlib, CUDA 12/13 and
ROCm 7/10 plugins), and writes the complete package.py.

For ROCm, the ROCm version each wheel was built with is read from the plugin's
PyPI summary ("ROCm:7.14.0"). --spack-max-hip gives the newest hip version
available in your Spack: a wheel built with a newer ROCm is skipped, because it
could not be concretized.
"""

import argparse
import datetime
import json
import os
import re
import sys
import urllib.request

PYPI = "https://pypi.org/pypi"

CUDA_MAJORS = ("12", "13")
ROCM_MAJORS = ("7", "10")
# Lower bound for hip when the PyPI summary does not give the ROCm version
# ("ROCm:unknown"): the minimum used by Spack's build-from-source recipe.
ROCM_FALLBACK_MIN = {"7": "7.2", "10": "10.0"}


def vkey(v):
    """Sort key for simple PEP 440 versions (x.y.z[.n][.postN])."""
    out = []
    for part in v.split("."):
        m = re.match(r"(post)?(\d+)$", part)
        if not m:
            return None  # pre-release (a0, b1, rc1...): ignored
        out.append((1 if m.group(1) else 0, int(m.group(2))))
    return out


class PyPIClient:
    def __init__(self, cache=None):
        self.cache = cache
        if cache:
            os.makedirs(cache, exist_ok=True)

    def get(self, project, version=None):
        name = f"{project}-{version}.json" if version else f"{project}.json"
        if self.cache and os.path.exists(os.path.join(self.cache, name)):
            with open(os.path.join(self.cache, name)) as f:
                data = json.load(f)
            return data if "info" in data else None
        url = f"{PYPI}/{project}/{version}/json" if version else f"{PYPI}/{project}/json"
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                data = json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise
        if self.cache:
            with open(os.path.join(self.cache, name), "w") as f:
                json.dump(data, f)
        return data


def linux_or_mac_wheels(files):
    """{tag: sha256} of the Linux x86_64/aarch64 and macOS arm64 wheels."""
    out = {}
    for f in files:
        if f.get("yanked") or f["packagetype"] != "bdist_wheel":
            continue
        fn = f["filename"]
        parts = fn[:-4].split("-")
        tag = "-".join(parts[-3:])
        plat = parts[-1]
        if re.match(r"manylinux_\d+_\d+_(x86_64|aarch64)$", plat) or plat == "macosx_11_0_arm64":
            out[tag] = f["digests"]["sha256"]
    return out


def rocm_built_with(summary):
    m = re.search(r"ROCm:\s*(?:Legacy ROCm\s*)?(\d+\.\d+\.\d+)", summary or "")
    return m.group(1) if m else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default=None, help="ISO date, default: one year ago")
    ap.add_argument("--out", default="package.py")
    ap.add_argument(
        "--spack-max-hip",
        default="7=7.14.0,10=10.1.0",
        help="newest hip per ROCm major in your Spack, e.g. 7=7.2.3 (a major left out is skipped)",
    )
    ap.add_argument("--cache", default=None)
    ap.add_argument(
        "--rocm-pin",
        action="append",
        default=[],
        metavar="JAXLIB:MAJOR=WHEEL@HIPMIN",
        help="force the AMD wheel and minimum hip for one jaxlib version, e.g. "
        "0.6.2:7=0.6.0@7.0 (AMD pairs plugin 0.6.0 with jaxlib 0.6.2)",
    )
    args = ap.parse_args()

    since = args.since or (datetime.date.today() - datetime.timedelta(days=365)).isoformat()
    max_hip = dict(kv.split("=") for kv in args.spack_max_hip.split(",") if kv)
    pins = {}
    for pin in args.rocm_pin:
        key, val = pin.split("=")
        jv, major = key.split(":")
        wheel, hipmin = val.split("@")
        pins[(jv, major)] = (wheel, hipmin)
    pypi = PyPIClient(args.cache)

    jaxlib = pypi.get("jaxlib")
    versions = []
    for v, files in jaxlib["releases"].items():
        if not files or vkey(v) is None:
            continue
        if min(f["upload_time"] for f in files)[:10] >= since:
            versions.append(v)
    versions.sort(key=vkey, reverse=True)
    if not versions:
        sys.exit(f"no jaxlib version since {since}")

    # Index of all ROCm plugin releases, used to pick .postN releases
    rocm_index = {}
    for major in ROCM_MAJORS:
        j = pypi.get(f"jax-rocm{major}-plugin")
        rocm_index[major] = list(j["releases"]) if j else []

    data, rocm_sel, excluded = {}, {}, []
    for v in versions:
        entry = {}
        jax = pypi.get("jax", v)
        entry["jax"] = next(
            f["digests"]["sha256"] for f in jax["urls"] if f["packagetype"] == "sdist"
        )
        entry["jaxlib"] = linux_or_mac_wheels(pypi.get("jaxlib", v)["urls"])
        for major in CUDA_MAJORS:
            for kind in ("plugin", "pjrt"):
                j = pypi.get(f"jax-cuda{major}-{kind}", v)
                if j:
                    entry[f"jax-cuda{major}-{kind}"] = linux_or_mac_wheels(j["urls"])

        rocm_sel[v] = {}
        for major in ROCM_MAJORS:
            if major not in max_hip:
                continue  # this ROCm major does not exist in the target Spack
            best = None
            pin = pins.get((v, major))
            cands = [pin[0]] if pin else [
                c for c in rocm_index[major]
                if vkey(c) and (c == v or re.fullmatch(re.escape(v) + r"\.post\d+", c))
            ]
            for c in cands:
                plug = pypi.get(f"jax-rocm{major}-plugin", c)
                pjrt = pypi.get(f"jax-rocm{major}-pjrt", c)
                if not plug or not pjrt:
                    continue
                pw = linux_or_mac_wheels(plug["urls"])
                jw = linux_or_mac_wheels(pjrt["urls"])
                if not pw or not jw:
                    continue
                built = pin[1] + ".0" if pin else rocm_built_with(plug["info"]["summary"])
                if built and vkey(built) > vkey(max_hip[major]):
                    excluded.append(
                        f"jax-rocm{major} {c} (built with ROCm {built} > hip@{max_hip[major]})"
                    )
                    continue  # ROCm too new for this Spack
                score = (len(pw), vkey(c))
                if best is None or score > best[0]:
                    best = (score, c, pw, jw, built)
            if best:
                _, c, pw, jw, built = best
                lo = ".".join(built.split(".")[:2]) if built else ROCM_FALLBACK_MIN[major]
                rocm_sel[v][major] = (c, f"{lo}:{major}", built or "unknown")
                entry[f"jax-rocm{major}-plugin"] = pw
                entry[f"jax-rocm{major}-pjrt"] = jw
        data[v] = entry

    # Python constraints read from jaxlib's requires_dist
    pyreq = {}
    for v in versions:
        info = pypi.get("jaxlib", v)["info"]
        pyreq[v] = {
            r.split(">=")[0].strip(): r.split(">=")[1].split(",")[0].strip()
            for r in info["requires_dist"] or []
            if ">=" in r and ";" not in r
        }

    with open(args.out, "w") as f:
        f.write(render(data, rocm_sel, pyreq, since, excluded, max_hip))
    print(f"{args.out}: {len(versions)} versions ({versions[-1]} -> {versions[0]})")
    for v in versions:
        print(f"  {v}: " + ", ".join(
            f"rocm{m}={c} (hip@{r}, built with ROCm {b})" for m, (c, r, b) in rocm_sel[v].items()
        ))


def fmt_data(data):
    lines = ["_WHEELS = {"]
    for v, entry in data.items():
        lines.append(f'    "{v}": {{')
        lines.append(f'        "jax": "{entry["jax"]}",')
        for proj, tags in entry.items():
            if proj == "jax":
                continue
            lines.append(f'        "{proj}": {{')
            for tag, sha in sorted(tags.items()):
                lines.append(f'            "{tag}": "{sha}",')
            lines.append("        },")
        lines.append("    },")
    lines.append("}")
    return "\n".join(lines)


def fmt_rocm(rocm_sel, excluded, max_hip):
    lines = [
        "# Wheels skipped because they were built with a ROCm newer than Spack's hip "
        f"({', '.join(f'{m}: {v}' for m, v in max_hip.items())}):"
    ] + [f"#   {e}" for e in excluded or ["none"]] + ["_ROCM = {"]
    for v, majors in rocm_sel.items():
        if not majors:
            continue
        items = ", ".join(
            f'"{m}": ("{c}", "{r}")' for m, (c, r, b) in majors.items()
        )
        built = ", ".join(f"ROCm {m}: built with ROCm {b}" for m, (c, r, b) in majors.items())
        lines.append(f'    "{v}": {{{items}}},  # {built}')
    lines.append("}")
    return "\n".join(lines)


def fmt_pydeps(pyreq):
    # Group the versions that share the same minimums
    by = {}
    for v, reqs in pyreq.items():
        for name, lo in reqs.items():
            by.setdefault((name, lo), []).append(v)
    lines = []
    for (name, lo), vs in sorted(by.items()):
        vs.sort(key=vkey)
        spack = "py-" + name.replace("_", "-").lower()
        lines.append(f'        depends_on("{spack}@{lo}:", when="@{vs[0]}:{vs[-1]}")')
    return "\n".join(lines)


def render(data, rocm_sel, pyreq, since, excluded, max_hip):
    return (
        TEMPLATE.replace("@@SINCE@@", since)
        .replace("@@TODAY@@", datetime.date.today().isoformat())
        .replace("@@PYDEPS@@", fmt_pydeps(pyreq))
        .replace("@@ROCM@@", fmt_rocm(rocm_sel, excluded, max_hip))
        .replace("@@WHEELS@@", fmt_data(data))
    )


TEMPLATE = r'''# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
#
# Generated by gen_py_jaxlib.py on @@TODAY@@ (versions released since @@SINCE@@).
# To add a version, rerun the generator instead of editing _WHEELS by hand.

import os
import re

from spack_repo.builtin.build_systems.cuda import CudaPackage
from spack_repo.builtin.build_systems.generic import Package
from spack_repo.builtin.build_systems.python import PythonExtension

from spack.package import *

# ROCm components loaded at run time by jax-rocm*-plugin / jax-rocm*-pjrt
# (based on the wheels' "with-rocm" extra and Spack's build-from-source recipe).
_ROCM_RUNTIME = [
    "hip",
    "hsa-rocr-dev",
    "comgr",
    "rocblas",
    "hipblas",
    "hipblaslt",
    "rocsolver",
    "hipsolver",
    "rocsparse",
    "hipsparse",
    "hipsparselt",
    "rocfft",
    "hipfft",
    "miopen-hip",
    "rccl",
    "roctracer-dev",
    "llvm-amdgpu",
    "rocminfo",
]

# jaxlib -> {ROCm major: (AMD wheel version, hip range)}
# The lower bound comes from the plugin's PyPI summary ("ROCm:X.Y.Z"); "unknown"
# means PyPI does not say, and the bound from the build-from-source recipe is used.
@@ROCM@@

# fmt: off
@@WHEELS@@
# fmt: on


def _wheel_url(project, version, tag):
    dist = project.replace("-", "_")
    pytag = tag.split("-")[0]
    return (
        f"https://files.pythonhosted.org/packages/{pytag}/{project[0]}/{project}/"
        f"{dist}-{version}-{tag}.whl"
    )


def _wheel_version(jaxlib_version, project):
    m = re.match(r"jax-rocm(\d+)-", project)
    return _ROCM[jaxlib_version][m.group(1)][0] if m else jaxlib_version


def _py_condition(tag):
    """'cp313-cp313t-...' -> '^python@3.13+freethreading'; 'py3-none-...' -> ''."""
    py, abi, _ = tag.split("-", 2)
    if py == "py3":
        return ""
    minor = int(py[3:])
    cond = f"^python@3.{minor}"
    if abi.endswith("t"):
        cond += "+freethreading"
    elif minor >= 13:
        cond += "~freethreading"
    return cond


def _platform_condition(tag):
    plat = tag.split("-")[-1]
    if plat.startswith("macosx"):
        return "platform=darwin target=aarch64:"
    arch = "aarch64" if plat.endswith("aarch64") else "x86_64"
    return f"platform=linux target={arch}:"


def _backend_condition(project):
    m = re.match(r"jax-cuda(\d+)-", project)
    if m:
        return f"+cuda ^cuda@{m.group(1)}"
    m = re.match(r"jax-rocm(\d+)-", project)
    if m:
        return f"+rocm ^hip@{m.group(1)}"
    return ""


def _resource_name(project, tag):
    py, abi, plat = tag.split("-", 2)
    arch = "aarch64" if "aarch64" in plat or "arm64" in plat else "x86_64"
    return f"{project}-{abi if py != 'py3' else 'py3'}-{arch}"


def _pythons(tags):
    """Set of (minor, free-threading) pairs covered by a set of wheels."""
    out = set()
    for tag in tags:
        py, abi, _ = tag.split("-", 2)
        if py != "py3":
            out.add((int(py[3:]), abi.endswith("t")))
    return out


def _arches(tags):
    return {"aarch64" if tag.endswith("aarch64") else "x86_64"
            for tag in tags if "manylinux" in tag}


def _manylinux_glibc(tag):
    m = re.search(r"manylinux_(\d+)_(\d+)_", tag)
    return (int(m.group(1)), int(m.group(2))) if m else None


class PyJaxlib(Package, PythonExtension, CudaPackage):
    """XLA library for JAX, installed from the official PyPI wheels.

    jaxlib is the binary part of JAX (XLA, the PJRT runtime, C++ kernels).
    This recipe does not use Bazel: it installs the wheels published by Google
    (jaxlib, jax-cuda{12,13}-plugin/pjrt) and by AMD (jax-rocm{7,10}-plugin/pjrt).
    CUDA/cuDNN/NCCL or ROCm come from Spack, as with jax[cuda12-local],
    jax[cuda13-local] or jax[rocm7-local].

    cuda_arch is optional: the wheels already contain code for every supported
    GPU. When set, it is only used to reject GPUs the wheels do not support
    (SM < 5.2, or SM < 7.5 with CUDA 13) and, through CudaPackage, to pick a CUDA
    version that still supports that GPU.

    Requirements Spack cannot express, which you need to check yourself:
    NVIDIA driver >= 525 (CUDA 12) or >= 580 (CUDA 13); an AMD GPU among the
    targets AMD compiles for (gfx908, gfx90a, gfx942, gfx950, gfx1030, gfx1100,
    gfx1101, gfx1200, gfx1201).
    """

    homepage = "https://github.com/jax-ml/jax"
    # The nominal source of each version is the jax sdist (~3 MB). It is only an
    # anchor: everything that gets installed comes from the resources (wheels)
    # declared below, selected by Python version, target and GPU backend.
    url = "https://files.pythonhosted.org/packages/source/j/jax/jax-0.12.1.tar.gz"

    license("Apache-2.0")

    import_modules = ["jaxlib"]

    # ------------------------------------------------------------------ variants
    variant("cuda", default=False, description="NVIDIA plugin (CUDA 12 or 13, chosen by ^cuda)")
    variant("rocm", default=False, description="AMD plugin (ROCm 7 or 10, chosen by ^hip)")
    variant(
        "nccl", default=True, when="+cuda", description="NCCL (required for multi-GPU)"
    )
    variant(
        "nvshmem",
        default=False,
        when="+cuda",
        description="NVSHMEM (only for NVSHMEM collectives)",
    )

    # ------------------------------------------------------ common dependencies
    extends("python")
    depends_on("py-pip", type="build")

    with default_args(type=("build", "run")):
        # requires_dist of the jaxlib wheels
@@PYDEPS@@

    # ----------------------------------------------------------- CUDA (NVIDIA)
    # requires_dist of jax-cuda{12,13}-plugin[with-cuda]:
    #   CUDA 12: nvcc >= 12.6.85 (CUDA 12.6.3), cuDNN >= 9.8 (>= 9.10.2.21 starting
    #            with 0.11.2), NCCL >= 2.18.1, NVSHMEM >= 3.2.5
    #   CUDA 13: nvcc >= 13.0.48 (CUDA 13.0.0), cuDNN >= 9.12.0.46, NCCL >= 2.27.7,
    #            NVSHMEM >= 3.3.20
    with default_args(type="run"):
        with when("+cuda"):
            depends_on("cuda@12.6.3:12,13.0.0:13")
            depends_on("cudnn@9.8:9", when="@:0.11.1 ^cuda@12")
            depends_on("cudnn@9.10.2.21:9", when="@0.11.2: ^cuda@12")
            depends_on("cudnn@9.12.0.46:9", when="^cuda@13")
        with when("+nccl"):
            depends_on("nccl@2.18.1:", when="^cuda@12")
            depends_on("nccl@2.27.7:", when="^cuda@13")
        with when("+nvshmem"):
            depends_on("nvshmem@3.2.5:", when="^cuda@12")
            depends_on("nvshmem@3.3.20:", when="^cuda@13")

    # --------------------------------------------------------------- ROCm (AMD)
    with default_args(type="run"):
        with when("+rocm"):
            for _dep in _ROCM_RUNTIME:
                depends_on(_dep)
            depends_on("rocprofiler-sdk", when="^hip@7:")
            depends_on("rocm-smi-lib", when="@:0.11.1")
            depends_on("amdsmi", when="@0.11.2:")
            # Union of the ROCm 7 / ROCm 10 ranges of each version; the major is
            # chosen with ^hip@7 or ^hip@10 (Spack's ROCm packages keep their own
            # versions consistent with each other).
            for _v, _majors in _ROCM.items():
                _ranges = ",".join(_r for _, _r in _majors.values())
                for _dep in _ROCM_RUNTIME:
                    depends_on(f"{_dep}@{_ranges}", when=f"@={_v}")

    # ----------------------------------------------------- platform conflicts
    requires(
        "target=x86_64:",
        "target=aarch64:",
        policy="one_of",
        msg="PyPI only publishes jaxlib wheels for x86_64 and aarch64",
    )
    conflicts("platform=windows", msg="Windows wheels are not supported by this recipe")
    conflicts("target=x86_64:", when="platform=darwin", msg="No wheels for Intel Macs")
    for _os in ("rhel7", "centos7", "sles12"):
        conflicts(f"os={_os}", msg="manylinux_2_27 wheels require glibc >= 2.27")
    conflicts("+cuda", when="+rocm", msg="Only one GPU backend at a time")

    # GPU architectures supported by the CUDA wheels (JAX installation guide)
    for _arch in CudaPackage.cuda_arch_values:
        _sm = int(re.match(r"\d+", _arch).group())
        if _sm < 52:
            conflicts(
                f"cuda_arch={_arch}", when="+cuda", msg="JAX CUDA wheels require SM 5.2 or newer"
            )
        elif _sm < 75:
            conflicts(
                f"cuda_arch={_arch}",
                when="+cuda ^cuda@13",
                msg="JAX CUDA 13 wheels require SM 7.5 or newer: use ^cuda@12",
            )
    conflicts("+cuda", when="platform=darwin", msg="CUDA: Linux only")
    conflicts("+rocm", when="platform=darwin", msg="ROCm: Linux only")
    conflicts("+rocm", when="target=aarch64:", msg="ROCm wheels: x86_64 only")
    # AMD went straight from ROCm 7 to ROCm 10: there is no ROCm 8 or 9.
    conflicts("^hip@:6", when="+rocm", msg="ROCm wheels: ROCm 7 or 10")
    conflicts("^hip@11:", when="+rocm", msg="No JAX wheels for ROCm 11+")

    # ------------------------------------------- versions, wheels and conflicts
    for _v, _w in _WHEELS.items():
        version(
            _v,
            sha256=_w["jax"],
            url=f"https://files.pythonhosted.org/packages/source/j/jax/jax-{_v}.tar.gz",
        )

        # Python: range and free-threading, based on the jaxlib wheels
        _py = _pythons(_w["jaxlib"])
        _minors = sorted({m for m, _ in _py})
        depends_on(
            f"python@3.{_minors[0]}:3.{_minors[-1]}", when=f"@={_v}", type=("build", "run")
        )
        for _m in _minors:
            if _m >= 13 and (_m, True) not in _py:
                conflicts(
                    f"^python@3.{_m}+freethreading",
                    when=f"@={_v}",
                    msg=f"No free-threaded jaxlib {_v} wheel for Python 3.{_m}",
                )

        # GPU backends: available wheels and covered Python versions
        for _kind, _majors, _dep in (("cuda", ("12", "13"), "cuda"), ("rocm", ("7", "10"), "hip")):
            _found = False
            for _major in _majors:
                _plugin = _w.get(f"jax-{_kind}{_major}-plugin")
                if not _plugin:
                    conflicts(
                        f"^{_dep}@{_major}",
                        when=f"@={_v} +{_kind}",
                        msg=f"No jax-{_kind}{_major} wheels for jaxlib {_v}",
                    )
                    continue
                _found = True
                for _m, _ft in sorted(_py - _pythons(_plugin)):
                    if _ft:
                        _cond = f"^python@3.{_m}+freethreading"
                    elif _m >= 13:
                        _cond = f"^python@3.{_m}~freethreading"
                    else:
                        _cond = f"^python@3.{_m}"
                    conflicts(
                        _cond,
                        when=f"@={_v} +{_kind} ^{_dep}@{_major}",
                        msg=f"jax-{_kind}{_major}-plugin {_v}: no wheel for this Python",
                    )
                for _arch in {"x86_64", "aarch64"} - _arches(_plugin):
                    conflicts(
                        f"target={_arch}:",
                        when=f"@={_v} +{_kind} ^{_dep}@{_major}",
                        msg=f"jax-{_kind}{_major}-plugin {_v}: no {_arch} wheel",
                    )
            if not _found:
                conflicts(f"+{_kind}", when=f"@={_v}", msg=f"No {_kind} wheels for jaxlib {_v}")

        # One resource (wheel) per project / Python / architecture combination
        for _project, _tags in _w.items():
            if _project == "jax":
                continue
            for _tag, _sha in _tags.items():
                _url = _wheel_url(_project, _wheel_version(_v, _project), _tag)
                _when = " ".join(
                    c
                    for c in (
                        f"@={_v}",
                        _platform_condition(_tag),
                        _backend_condition(_project),
                        _py_condition(_tag),
                    )
                    if c
                )
                # The destination folder is named after the wheel's canonical file name
                resource(
                    name=_resource_name(_project, _tag),
                    url=_url,
                    sha256=_sha,
                    expand=False,
                    placement=f"wheels/{os.path.basename(_url)}",
                    when=_when,
                )

    # Do not leave loop variables behind as class attributes
    for _n in [n for n in locals() if re.match(r"_[a-z]", n)]:
        del locals()[_n]
    del _n

    # ------------------------------------------------------------- installation
    def _wheel_files(self):
        """Wheels staged by Spack, copied under their canonical file name
        (pip rejects a file whose name does not follow the wheel naming
        convention, which can happen with a mirror)."""
        root = join_path(self.stage.source_path, "wheels")
        out_dir = join_path(self.stage.path, "wheels-canonical")
        mkdirp(out_dir)
        wheels = []
        for canonical in sorted(os.listdir(root)):
            files = os.listdir(join_path(root, canonical))
            if len(files) != 1:
                raise InstallError(f"{canonical}: expected exactly one wheel, found {files}")
            dest = join_path(out_dir, canonical)
            copy(join_path(root, canonical, files[0]), dest)
            wheels.append(dest)
        return wheels

    def _check_glibc(self, wheels):
        if not self.spec.satisfies("platform=linux"):
            return
        need = max(filter(None, (_manylinux_glibc(os.path.basename(w)) for w in wheels)))
        try:
            have = os.confstr("CS_GNU_LIBC_VERSION").split()[1]
            have = tuple(int(x) for x in have.split(".")[:2])
        except (ValueError, OSError, AttributeError, IndexError):
            return  # non-glibc libc (musl...): pip will reject the wheels itself
        if have < need:
            raise InstallError(
                f"These wheels require glibc >= {need[0]}.{need[1]}, "
                f"but the system provides {have[0]}.{have[1]}"
            )

    def install(self, spec, prefix):
        wheels = self._wheel_files()
        if not any(os.path.basename(w).startswith("jaxlib-") for w in wheels):
            raise InstallError(f"No jaxlib wheel for {spec.format('{python.version} {arch}')}")
        self._check_glibc(wheels)
        # pip options spelled out: PythonPipBuilder.std_args() changed signature
        # across spack-packages releases.
        python(
            "-m", "pip", "-vvv", "--no-input", "--no-cache-dir", "--disable-pip-version-check",
            "install", "--no-deps", "--ignore-installed", "--no-build-isolation",
            "--no-warn-script-location", "--no-index", f"--prefix={prefix}", *wheels,
        )

    # ------------------------------------------------------------ environment
    def _lib_dirs(self, dep, *names):
        dirs = []
        for name in names:
            libs = find_libraries(name, root=self.spec[dep].prefix, shared=True, recursive=True)
            dirs.extend(d for d in libs.directories if d not in dirs)
        return dirs

    def setup_run_environment(self, env: EnvironmentModifications) -> None:
        spec = self.spec
        if spec.satisfies("+cuda"):
            # The plugin loads its libraries with dlopen: Spack's RPATH does not
            # apply to the .so files shipped in the wheels.
            libdirs = self._lib_dirs(
                "cuda",
                "libcudart", "libcublas", "libcublasLt", "libcufft", "libcusolver",
                "libcusparse", "libcupti", "libnvJitLink", "libnvrtc",
            )
            libdirs += self._lib_dirs("cudnn", "libcudnn")
            if spec.satisfies("+nccl"):
                libdirs += self._lib_dirs("nccl", "libnccl")
            if spec.satisfies("+nvshmem"):
                libdirs += self._lib_dirs("nvshmem", "libnvshmem_host")
            for d in libdirs:
                env.prepend_path("LD_LIBRARY_PATH", d)
            # ptxas, nvlink and libdevice (nvvm) are looked up at run time
            env.prepend_path("PATH", spec["cuda"].prefix.bin)
            env.append_flags("XLA_FLAGS", f"--xla_gpu_cuda_data_dir={spec['cuda'].prefix}")

        if spec.satisfies("+rocm"):
            for dep in _ROCM_RUNTIME + ["rocprofiler-sdk", "rocm-smi-lib", "amdsmi"]:
                if dep in spec:
                    for sub in ("lib", "lib64"):
                        d = join_path(spec[dep].prefix, sub)
                        if os.path.isdir(d):
                            env.prepend_path("LD_LIBRARY_PATH", d)
            # AMD's wheels assume a single ROCm tree (/opt/rocm). With Spack's
            # separate prefixes, point ROCM_PATH at hip and expose ld.lld and the
            # llvm-amdgpu bitcode. A system ROCm declared as an external remains
            # the safest setup.
            env.set("ROCM_PATH", spec["hip"].prefix)
            llvm = spec["llvm-amdgpu"].prefix
            env.prepend_path("PATH", llvm.bin)
            bitcode = join_path(llvm, "amdgcn", "bitcode")
            if os.path.isdir(bitcode):
                env.set("HIP_DEVICE_LIB_PATH", bitcode)
'''


if __name__ == "__main__":
    main()
