import base64
import logging
import subprocess


logger = logging.getLogger(__name__)


def speak_offline(
    text: str,
    voice: str = "Microsoft Zira Desktop",
) -> bool:
    """Speak text using Windows built-in offline speech synthesis."""

    if not text or not text.strip():
        raise ValueError("Speech text cannot be empty.")

    voice_b64 = base64.b64encode(
        voice.encode("utf-8")
    ).decode("ascii")

    text_b64 = base64.b64encode(
        text.encode("utf-8")
    ).decode("ascii")

    script = f"""
Add-Type -AssemblyName System.Speech

$voice = [Text.Encoding]::UTF8.GetString(
    [Convert]::FromBase64String('{voice_b64}')
)

$text = [Text.Encoding]::UTF8.GetString(
    [Convert]::FromBase64String('{text_b64}')
)

$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer

try {{
    $synth.SelectVoice($voice)
    $synth.Speak($text)
}}
finally {{
    $synth.Dispose()
}}
"""

    encoded_script = base64.b64encode(
        script.encode("utf-16le")
    ).decode("ascii")

    try:
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-EncodedCommand",
                encoded_script,
            ],
            capture_output=True,
            text=True,
            timeout=120,
            check=True,
        )

        return result.returncode == 0

    except Exception:
        logger.exception("Offline speech synthesis failed.")
        raise
    