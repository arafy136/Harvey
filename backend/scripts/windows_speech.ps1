$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
try {
    Add-Type -AssemblyName System.Speech
    $recognizer = [System.Speech.Recognition.SpeechRecognitionEngine]::new([System.Globalization.CultureInfo]::GetCultureInfo('en-US'))
    try {
        $recognizer.SetInputToDefaultAudioDevice()
        $recognizer.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new())
        $recognizer.InitialSilenceTimeout = [TimeSpan]::FromSeconds(8)
        $recognizer.EndSilenceTimeout = [TimeSpan]::FromMilliseconds(900)
        $result = $recognizer.Recognize([TimeSpan]::FromSeconds(12))
        $text = if ($null -eq $result) { '' } else { $result.Text }
        [Console]::Write(($text | ConvertTo-Json -Compress))
    } finally {
        $recognizer.Dispose()
    }
} catch {
    [Console]::Error.Write('Windows speech recognition could not access the microphone.')
    exit 1
}
