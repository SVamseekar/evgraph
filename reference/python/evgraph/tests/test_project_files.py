import pytest
from growth import SIZE, read_fast

from evgraph.adapters._code_owners import count_owners
from evgraph.adapters._project_files import (
    BUILD_FILES,
    VERSION_FILES,
    compiler_options,
    exact_versions,
    release_file_kind,
)


@pytest.mark.parametrize("name, text, count", [
    (".python-version", "3.12.4\n", 1),
    (".python-version", "3.12\n", 0),
    (".python-version", "# 3.12.4\npypy3.10-7.3.12", 0),
    (".nvmrc", "v20.11.1", 1),
    (".nvmrc", "lts/*", 0),
    (".nvmrc", "20", 0),
    (".tool-versions", "nodejs 20.11.1\npython latest # 3.12.4\nruby 3.3", 1),
    (".tool-versions", "jo@b.org 1.2.3", 0),
    ("rust-toolchain.toml", '[toolchain]\nchannel = "1.75.0"', 1),
    ("rust-toolchain.toml", 'channel = "stable"', 0),
    ("go.mod", "go 1.27.5\ntoolchain go1.27.5", 1),
    ("go.mod", "go 1.27.5", 0),
    ("go.mod", "// toolchain go1.27.5", 0),
])
def test_how_many_exact_versions(name, text, count):
    assert len(exact_versions(name, text)) == count


def test_versions_name_the_tool():
    assert exact_versions("go.mod", "toolchain go1.27.5\n") == ("Go go1.27.5",)
    assert exact_versions(".tool-versions", "golang 1.27.5\nnodejs 20.11.1") == ("golang 1.27.5", "nodejs 20.11.1")


@pytest.mark.parametrize("name, text, expected", [
    ("Makefile", "CFLAGS += -D_FORTIFY_SOURCE=2 -fstack-protector-strong",
     ("-D_FORTIFY_SOURCE", "-fstack-protector-strong")),
    ("Makefile", "CFLAGS += -D_FORTIFY_SOURCE=0 -fcf-protection=none -ftrivial-auto-var-init=uninitialized "
     "-mbranch-protection=none", ()),
    ("Makefile", "# -fhardened\nX = 1 # -fhardened", ()),
    ("configure.ac", 'dnl -fhardened\nCFLAGS="$CFLAGS -fcf-protection=full"', ("-fcf-protection",)),
    ("CMakeLists.txt", "add_compile_options(-fPIE)\nadd_link_options(-pie)", ("-fPIE -pie",)),
    ("Makefile", "all:\n\t@# -fhardened\n\t-# -fhardened\n\t@-# -fhardened", ()),
    ("Makefile", "CFLAGS=-fPIE", ()),
    ("Makefile", "LDFLAGS=-Wl,-z,relro,-z,now", ("-Wl,-z,relro", "-Wl,-z,now")),
    ("meson.build", "args = ['-Wl,-z,relro', '-Wl,-z,now']", ("-Wl,-z,relro", "-Wl,-z,now")),
    ("Makefile", "CFLAGS=-Wp,-D_FORTIFY_SOURCE=3", ("-D_FORTIFY_SOURCE",)),
    ("Makefile", "X=-fno-stack-protector-strong -U_FORTIFY_SOURCE", ()),
    ("Makefile", "X=-D_FORTIFY_SOURCE=2 -D_FORTIFY_SOURCE=0", ("-D_FORTIFY_SOURCE",)),
    ("Makefile", "X=-fhardened -Wl,-z,now -pie -fPIE -fcf-protection",
     ("-fcf-protection", "-fPIE -pie", "-Wl,-z,now", "-fhardened")),
])
def test_compiler_options(name, text, expected):
    assert compiler_options(name, text) == expected


def test_owners_are_counted_once():
    assert count_owners("* @a @o/t # @no\n#x @z\n/p\n/q dev@example.com @A") == 3


@pytest.mark.parametrize("text, count", [
    ("*.js @bob#web @team", 1), ("/src/C#/ @bob", 0), ("* @bob carol", 0), ("* @bob jo@example", 0), ("[ab] @bob", 0),
    ("* @bob\u00a0@carol", 0), ("!x @bob", 1), ("* @bob\r\n/x @carol\r\n", 2),
])
def test_owners_are_counted_only_where_github_reads_the_line(text, count):
    assert count_owners(text) == count


@pytest.mark.parametrize("name, kind", [
    ("gh_2.108.0_checksums.txt", "checksum-file"), ("SHA256SUMS", "checksum-file"), ("ruff.tar.gz.sha256", "checksum-file"),
    ("sha256.sum", "checksum-file"), ("uv.tar.gz.sha256sum", "checksum-file"), ("uv.sha256sum.asc", "signature-file"),
    ("notes-sha256.summary", None), ("tool-sha256.sum", None),
    ("checksums.txt.asc", "signature-file"), ("grype_checksums.txt.sigstore.json", "signature-file"),
    ("cosign-linux-amd64.sbom.json", "sbom-file"), ("pillow-13.0.0.cdx.json", "sbom-file"), ("bom.json", "sbom-file"),
    ("tool_1.10.0_linux_amd64.bom.json", "sbom-file"), ("caddy_linux.sbom", "sbom-file"), ("app-sbom.json", "sbom-file"),
    ("sbom-linux-amd64.json", "sbom-file"), ("caddy_linux.sbom.sig", "signature-file"), ("asbom.json", None),
    ("sbom-notes.txt", None),
    ("dist-manifest.json", None), ("tool.tar.gz", None),
])
def test_release_files(name, kind):
    assert release_file_kind(name) == kind


@pytest.mark.parametrize("part", [
    "a", " ", "\n", "#", " #", "dnl ", "a=", "A+=-", ",", "-Wl,", "-Wl,-z,", "-z,", "(", "@", "a@", "* @a/",
    "1", "1.", "channel = '", "toolchain ", "a 1.2.3\n", "-D_FORTIFY_SOURCE=1 ", "@", " @-",
])
def test_hostile_text_is_read_fast(part):
    text = (part * SIZE)[:SIZE]
    numbered = " ".join(f"-x{n}" for n in range(SIZE // 7))
    for text in (text, numbered):
        read_fast(lambda size: count_owners(text[:size]))
        for name in VERSION_FILES:
            read_fast(lambda size: exact_versions(name, text[:size]))
        for name in BUILD_FILES:
            read_fast(lambda size: compiler_options(name, text[:size]))
