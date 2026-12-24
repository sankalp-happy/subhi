// Reads 16 kHz mono Int16 PCM on stdin, cuts it at pauses, writes one
// {"text":str,"guesses":[str]} line per piece on stdout. "guesses" are only for spotting the name.
// Usage: ears NAME
//
// Each piece gets a fresh transcription (about 0.1 s). Streaming one long session was slower: it settles a
// sentence 1.5 s after it ends, and forcing it to finish early garbled the start of the next sentence.
import AVFoundation
import Speech

let step = 800  // 50 ms
let pause = 6, preroll = 5  // steps; the preroll keeps soft starts like the "S" of "Subhi"
let longest = 20 * 30  // steps; cut a monologue after 30 s
// ponytail: fixed loudness threshold; use Speech's SpeechDetector if noisy calls keep it open
let loud = 0.005 * 32768
let format = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16000, channels: 1, interleaved: true)!

// SpeechTranscriber writes the better sentence but turns a lone "Subhi" into "So be". DictationTranscriber accepts
// a hint for the name. Together they caught it in 30 of 30 synthetic clips; SpeechTranscriber alone, 18.
func transcribe(_ pcm: [Int16], _ name: String) async throws -> (text: String, guesses: [String]) {
  let speech = SpeechTranscriber(locale: Locale(identifier: "en_IN"), transcriptionOptions: [], reportingOptions: [], attributeOptions: [])
  let dictation = DictationTranscriber(
    locale: Locale(identifier: "en_US"), contentHints: [.shortForm], transcriptionOptions: [.punctuation],
    reportingOptions: [.alternativeTranscriptions], attributeOptions: [])
  let hint = AnalysisContext()
  hint.contextualStrings[.general] = [name, "Hey \(name)"]

  @Sendable func run(_ module: any SpeechModule) async throws {
    let analyzer = SpeechAnalyzer(modules: [module])
    try await analyzer.setContext(hint)
    let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(pcm.count))!
    buffer.frameLength = AVAudioFrameCount(pcm.count)
    buffer.int16ChannelData![0].update(from: pcm, count: pcm.count)
    let (stream, feed) = AsyncStream<AnalyzerInput>.makeStream()
    feed.yield(AnalyzerInput(buffer: buffer))
    feed.finish()
    try await analyzer.start(inputSequence: stream)
    try await analyzer.finalizeAndFinishThroughEndOfInput()
  }
  async let text = speech.results.reduce(into: "") { $0 += String($1.text.characters) }
  async let guesses = dictation.results.reduce(into: [String]()) {
    $0.append(String($1.text.characters))
    $0 += $1.alternatives.map { String($0.characters) }
  }
  async let one: Void = run(speech)
  async let two: Void = run(dictation)
  _ = try await (one, two)
  return try await (text.trimmingCharacters(in: .whitespaces), guesses)
}

@main struct Ears {
  static func main() async throws {
    let name = CommandLine.arguments[1]
    let (pieces, send) = AsyncStream<[Int16]>.makeStream()
    Thread.detachNewThread {
      var piece: [Int16] = [], quiet = 0, voiced = 0
      while true {
        let d = FileHandle.standardInput.readData(ofLength: step * 2)
        let chunk = d.withUnsafeBytes { Array($0.bindMemory(to: Int16.self)) }
        piece += chunk
        let rms = (chunk.reduce(0.0) { $0 + Double($1) * Double($1) } / Double(max(chunk.count, 1))).squareRoot()
        if rms > loud { voiced += 1; quiet = 0 } else { quiet += 1 }
        if voiced > 0 && (quiet >= pause || piece.count >= longest * step || d.isEmpty) {
          if voiced > 1 { send.yield(piece) }
          piece = []; voiced = 0
        }
        if voiced == 0 { piece = piece.suffix(preroll * step) }
        if d.isEmpty { send.finish(); return }
      }
    }
    _ = try await transcribe([Int16](repeating: 0, count: 16000), name)  // the first run loads the models
    for await piece in pieces {
      let (text, guesses) = try await transcribe(piece, name)
      if text.isEmpty && guesses.isEmpty { continue }
      FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: ["text": text, "guesses": guesses] as [String: Any]) + Data("\n".utf8))
    }
  }
}
