"""Capture one short phrase with the installed Windows speech recognizer."""
import json
import sys
import os
from pathlib import Path


def main():
    import clr
    assembly = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "assembly" / "GAC_MSIL" / "System.Speech" / "v4.0_4.0.0.0__31bf3856ad364e35" / "System.Speech.dll"
    clr.AddReference(str(assembly))
    from System import TimeSpan
    from System.Globalization import CultureInfo
    from System.Speech.Recognition import SpeechRecognitionEngine, DictationGrammar

    recognizer = SpeechRecognitionEngine(CultureInfo.GetCultureInfo("en-US"))
    try:
        recognizer.SetInputToDefaultAudioDevice()
        recognizer.LoadGrammar(DictationGrammar())
        recognizer.InitialSilenceTimeout = TimeSpan.FromSeconds(8)
        recognizer.EndSilenceTimeout = TimeSpan.FromMilliseconds(900)
        result = recognizer.Recognize(TimeSpan.FromSeconds(12))
        sys.stdout.write(json.dumps(result.Text if result is not None else ""))
        sys.stdout.flush()
    finally:
        recognizer.Dispose()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.stderr.write("Windows speech recognition could not start.")
        sys.exit(1)
