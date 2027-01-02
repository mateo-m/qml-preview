import ComputerMultimedia 5.15 as Computer

// Hides the `source` of the real type, thus the app reads the address that it wrote.
Computer.MediaPlayer {
    id: player

    property url source

    onSourceChanged: previewVideo.open(player, source)
    onPositionChanged: if (position > 0) previewVideo.tellPlaying(source)
}
