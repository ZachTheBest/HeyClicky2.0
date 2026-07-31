$ErrorActionPreference = "Stop"

try {
    Add-Type -AssemblyName System.Speech
    $recognizers = [System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers()
    Write-Output "recognizer_count=$($recognizers.Count)"
    foreach ($recognizer in $recognizers) {
        Write-Output "recognizer=$($recognizer.Culture.Name)|$($recognizer.Description)"
    }

    if ($recognizers.Count -eq 0) {
        throw "Windows has no System.Speech recognition language installed."
    }

    $engine = New-Object System.Speech.Recognition.SpeechRecognitionEngine
    $engine.SetInputToDefaultAudioDevice()
    Write-Output "default_microphone=ok"
    $engine.Dispose()
}
catch {
    Write-Output "voice_error=$($_.Exception.Message)"
    exit 1
}
