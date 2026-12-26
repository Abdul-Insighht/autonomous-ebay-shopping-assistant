"""Windows Python builder for ArtemisAccessibilityHelper.apk without Gradle daemon."""

import datetime
import glob
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

DIR = Path(__file__).resolve().parent
os.chdir(DIR)

# 1. Locate Android SDK
sdk_root = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
if not sdk_root:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        cand = Path(local_app_data) / "Android" / "Sdk"
        if cand.exists():
            sdk_root = str(cand)

if not sdk_root or not os.path.isdir(sdk_root):
    print("Error: Android SDK not found.", file=sys.stderr)
    sys.exit(1)

sdk_path = Path(sdk_root)
build_tools_dir = sdk_path / "build-tools"
platforms_dir = sdk_path / "platforms"

build_tools_versions = sorted([p for p in build_tools_dir.iterdir() if p.is_dir()], key=lambda x: str(x.name))
platform_versions = sorted([p for p in platforms_dir.iterdir() if (p / "android.jar").exists()], key=lambda x: str(x.name))

if not build_tools_versions:
    print(f"Error: No build-tools in {build_tools_dir}", file=sys.stderr)
    sys.exit(1)
if not platform_versions:
    print(f"Error: No platform with android.jar in {platforms_dir}", file=sys.stderr)
    sys.exit(1)

build_tools = build_tools_versions[-1]
p35 = [p for p in platform_versions if "35" in p.name]
platform = p35[0] if p35 else platform_versions[-1]
android_jar = platform / "android.jar"

# 2. Locate Java compiler
java_home = os.environ.get("JAVA_HOME")
if not java_home:
    cand = Path("C:/Program Files/Android/Android Studio/jbr")
    if (cand / "bin" / "javac.exe").exists():
        java_home = str(cand)

if not java_home or not (Path(java_home) / "bin" / "javac.exe").exists():
    print("Error: javac.exe not found in JAVA_HOME or Android Studio.", file=sys.stderr)
    sys.exit(1)

os.environ["JAVA_HOME"] = java_home
os.environ["PATH"] = f"{Path(java_home) / 'bin'};{os.environ.get('PATH', '')}"

javac = str(Path(java_home) / "bin" / "javac.exe")
keytool = str(Path(java_home) / "bin" / "keytool.exe")

def tool(name: str) -> str:
    for suffix in [".exe", ".bat", ".cmd", ""]:
        p = build_tools / f"{name}{suffix}"
        if p.exists():
            return str(p)
    print(f"Error: {name} not found in {build_tools}", file=sys.stderr)
    sys.exit(1)

aapt2 = tool("aapt2")
d8 = tool("d8")
zipalign = tool("zipalign")
apksigner = tool("apksigner")

# 3. Locate dependencies (okhttp, okio, kotlin-stdlib)
home = os.path.expanduser("~")
cache_dir = Path(home) / ".gradle" / "caches"
libs_dir = DIR / "libs"

def find_jar(pattern: str) -> str | None:
    # Check local libs folder first
    if libs_dir.exists():
        local_found = glob.glob(str(libs_dir / pattern))
        if local_found:
            return local_found[0]
    found = glob.glob(str(cache_dir / "**" / pattern), recursive=True)
    binaries = [f for f in found if not f.endswith("-sources.jar") and not f.endswith("-javadoc.jar")]
    return binaries[0] if binaries else None

okhttp_jar = find_jar("okhttp-4*.jar")
okio_jar = find_jar("okio-jvm-3*.jar")
kotlin_jar = find_jar("kotlin-stdlib-1.9*.jar") or find_jar("kotlin-stdlib-*.jar")

dep_jars = [j for j in [okhttp_jar, okio_jar, kotlin_jar] if j]
print("Found dependencies:", [Path(j).name for j in dep_jars])

# 4. Read Version
gradle_file = DIR / "app" / "build.gradle.kts"
content = gradle_file.read_text(encoding="utf-8")
version_code = re.search(r'versionCode\s*=\s*(\d+)', content).group(1)
version_name = re.search(r'versionName\s*=\s*"([^"]+)"', content).group(1)

print("=" * 50)
print(" Building ArtemisAccessibilityHelper.apk (AutoMobius Helper)")
print(f" Version:     {version_name} (code {version_code})")
print(f" Build Tools: {build_tools.name}")
print(f" Platform:    {platform.name}")
print(f" Java:        {javac}")
print("=" * 50)

build_dir = DIR / "build"
if build_dir.exists():
    shutil.rmtree(build_dir)

gen_dir = build_dir / "gen"
obj_dir = build_dir / "obj"
apk_dir = build_dir / "apk"
res_compiled_dir = build_dir / "res_compiled"

for d in [gen_dir, obj_dir, apk_dir, res_compiled_dir]:
    d.mkdir(parents=True, exist_ok=True)

print("-> Compiling resources...")
subprocess.run([
    aapt2, "compile", "--dir", "app/src/main/res", "-o", str(res_compiled_dir / "res.zip")
], check=True)

print("-> Linking APK...")
subprocess.run([
    aapt2, "link",
    "-I", str(android_jar),
    "--manifest", "app/src/main/AndroidManifest.xml",
    "--min-sdk-version", "24",
    "--target-sdk-version", "35",
    "--version-code", str(version_code),
    "--version-name", str(version_name),
    "--java", str(gen_dir),
    "-o", str(apk_dir / "unaligned.apk"),
    str(res_compiled_dir / "res.zip"),
], check=True)

print("-> Compiling Java sources...")
java_files = [str(p) for p in gen_dir.rglob("*.java")] + [str(p) for p in (DIR / "app/src/main/java").rglob("*.java")]
classpath = ";".join([str(android_jar)] + dep_jars)

subprocess.run([
    javac, "-encoding", "UTF-8",
    "-source", "8", "-target", "8",
    "-Xlint:-options",
    "-cp", classpath,
    "-d", str(obj_dir),
    *java_files,
], check=True)

print("-> Dexing with D8...")
classes_jar = obj_dir / "app_classes.jar"
with zipfile.ZipFile(classes_jar, "w", compression=zipfile.ZIP_STORED) as jf:
    for cf in obj_dir.rglob("*.class"):
        jf.write(cf, cf.relative_to(obj_dir))

subprocess.run([
    d8,
    "--lib", str(android_jar),
    "--output", str(apk_dir),
    "--min-api", "24",
    str(classes_jar),
    *dep_jars,
], check=True)

print("-> Packaging DEX into APK...")
with zipfile.ZipFile(apk_dir / "unaligned.apk", "a", compression=zipfile.ZIP_DEFLATED) as apk:
    for dex in apk_dir.glob("*.dex"):
        apk.write(dex, dex.name)

keystore_path = DIR / "debug.keystore"
if not keystore_path.exists():
    print("Creating debug.keystore...")
    subprocess.run([
        keytool, "-genkey", "-v", "-keystore", str(keystore_path),
        "-storepass", "android", "-alias", "androiddebugkey", "-keypass", "android",
        "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
        "-dname", "CN=Artemis Debug,O=Artemis,C=US",
    ], check=True)

jarsigner = str(Path(java_home) / "bin" / "jarsigner.exe")
print("-> Signing v1 with jarsigner...")
subprocess.run([
    jarsigner,
    "-keystore", str(keystore_path),
    "-storepass", "android",
    "-keypass", "android",
    "-sigalg", "SHA256withRSA",
    "-digestalg", "SHA-256",
    str(apk_dir / "unaligned.apk"),
    "androiddebugkey",
], check=True)

print("-> Zipaligning...")
subprocess.run([
    zipalign, "-f", "-p", "4",
    str(apk_dir / "unaligned.apk"),
    str(apk_dir / "aligned.apk"),
], check=True)

print("-> Signing v2/v3 with apksigner...")
output_apk = DIR / "ArtemisAccessibilityHelper.apk"
subprocess.run([
    apksigner, "sign",
    "--ks", str(keystore_path),
    "--ks-pass", "pass:android",
    "--key-pass", "pass:android",
    "--ks-key-alias", "androiddebugkey",
    "--v1-signing-enabled", "true",
    "--v2-signing-enabled", "true",
    "--v3-signing-enabled", "true",
    "--out", str(output_apk),
    str(apk_dir / "aligned.apk"),
], check=True)

root_apk = DIR / "../../AutoMobiusHelper.apk"
shutil.copy2(output_apk, root_apk)

print("-> Writing helper_manifest.json...")
apk_bytes = output_apk.read_bytes()
digest = hashlib.sha256(apk_bytes).hexdigest()
manifest = {
    "package": "com.artemis.helper",
    "version_code": int(version_code),
    "version_name": version_name,
    "sha256": digest,
    "built_at": datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat(),
}
(DIR / "helper_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
print(json.dumps(manifest, indent=2))

print("=" * 50)
print(" Build SUCCESSFUL!")
print(f" Artifact: {output_apk} ({len(apk_bytes) / 1024:.1f} KB)")
print("=" * 50)
