// Reads 16 kHz mono Int16 PCM on stdin, cuts it at pauses, writes one
// {"text":str,"guesses":[str]} line per piece on stdout. "guesses" are only for spotting the name.
// Usage: ears NAME [HINTS_FILE]
// HINTS_FILE has a word or phrase to expect on each line, the likeliest first. It may appear, change or go while
// this runs. Only the first 100 are used: with 200, fewer were heard.
//
// Each piece gets a fresh transcription, started halfway into the pause so that it is done when the pause is, and
// thrown away if the speaker carries on. Streaming one long session was slower: it settles a
// sentence 1.5 s after it ends, and forcing it to finish early garbled the start of the next sentence.
import AVFoundation
import Speech

let step = 800  // 50 ms
let pause = 6, preroll = 5  // steps; the preroll keeps soft starts like the "J" of "Jarvis"
let early = 3  // steps of quiet after which transcribing starts
let longest = 20 * 30  // steps; cut a monologue after 30 s
// ponytail: fixed loudness threshold; use Speech's SpeechDetector if noisy calls keep it open
let loud = 0.005 * 32768
let format = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16000, channels: 1, interleaved: true)!

typealias Line = (text: String, guesses: [String])

// SpeechTranscriber writes the better sentence but can turn a lone "Jarvis" into "Jada" in a noisy call. DictationTranscriber
// accepts hints. Together they caught the name in 44 of 48 noisy synthetic clips; SpeechTranscriber alone, 35.
// Getting them ready takes 0.08 s, or 0.25 s with 100 hints, so it is done before the piece is there.
func prepare(_ name: String, _ hints: [String]) async throws -> @Sendable ([Int16]) async throws -> Line {
  let speech = SpeechTranscriber(locale: Locale(identifier: "en_IN"), transcriptionOptions: [], reportingOptions: [], attributeOptions: [])
  let dictation = DictationTranscriber(
    locale: Locale(identifier: "en_US"), contentHints: [.shortForm], transcriptionOptions: [.punctuation],
    reportingOptions: [.alternativeTranscriptions], attributeOptions: [])
  let analyzers = [SpeechAnalyzer(modules: [speech]), SpeechAnalyzer(modules: [dictation])]
  let context = AnalysisContext()
  context.contextualStrings[.general] = [name, "Hey \(name)"] + hints.map(spoken)
  try await analyzers[1].setContext(context)
  for analyzer in analyzers { try await analyzer.prepareToAnalyze(in: format) }

  return { pcm in
    @Sendable func run(_ analyzer: SpeechAnalyzer) async throws {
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
    async let parts = dictation.results.reduce(into: [[String]]()) {
      $0.append([String($1.text.characters)] + $1.alternatives.map { String($0.characters) })
    }
    async let one: Void = run(analyzers[0])
    async let two: Void = run(analyzers[1])
    _ = try await (one, two)
    let guesses = try await parts
    return try await (repair(text.trimmingCharacters(in: .whitespaces), guesses, [name] + hints), guesses.flatMap { $0 })
  }
}

func read(_ file: String) -> [String] {
  var seen: Set<[Character]> = [[]]
  let lines = String(decoding: FileManager.default.contents(atPath: file) ?? Data(), as: UTF8.self).split(whereSeparator: \.isNewline)
  return Array(lines.map { $0.trimmingCharacters(in: .whitespaces) }.filter { seen.insert(letters($0)).inserted }.prefix(100))
}

// PyCG was heard in 1 of 10 clips when hinted like that, and in 9 as "Py CG".
func spoken(_ hint: String) -> String {
  hint.replacing(#/[_-]/#, with: " ").replacing(#/([a-z0-9])([A-Z])/#) { "\($0.1) \($0.2)" }.replacing(#/([A-Z])([A-Z][a-z])/#) { "\($0.1) \($0.2)" }
}

func letters(_ s: some StringProtocol) -> [Character] { s.lowercased().filter { $0.isLetter || $0.isNumber } }

// The runs of whole words that spell `want`, however they are split: "trace weave" is TraceWeave.
func places(of want: [Character], in words: [[Character]]) -> [ClosedRange<Int>] {
  words.indices.compactMap { i in
    var run: [Character] = [], j = i
    while j < words.count && run.count < want.count { run += words[j]; j += 1 }
    return run == want && !words[i].isEmpty ? i...(j - 1) : nil
  }
}

// Edit distance, and for each letter of `b` the letter of `a` it lines up with.
func align(_ a: [Character], _ b: [Character]) -> (distance: Int, places: [Int]) {
  var d = [Array(0...b.count)]
  for i in 0..<a.count {
    d.append([i + 1])
    for j in 0..<b.count { d[i + 1].append(min(d[i][j] + (a[i] == b[j] ? 0 : 1), d[i][j + 1] + 1, d[i + 1][j] + 1)) }
  }
  var i = a.count, j = b.count, places = [Int](repeating: 0, count: j)
  while j > 0 {
    if i > 0 && d[i][j] == d[i - 1][j - 1] + (a[i - 1] == b[j - 1] ? 0 : 1) { i -= 1; j -= 1; places[j] = i }
    else if i > 0 && d[i][j] == d[i - 1][j] + 1 { i -= 1 }
    else { j -= 1; places[j] = i }
  }
  return (d[a.count][b.count], places)
}

// Only DictationTranscriber listens to hints, but its sentences are worse. So where it heard a hint, put the hint in
// the good sentence, over the words at the same place, if they look at all alike.
func repair(_ text: String, _ parts: [[String]], _ hints: [String]) -> String {
  var words = text.split(separator: " ").map(String.init)
  func put(_ hint: String, _ at: ClosedRange<Int>) {
    let end = words[at.upperBound].suffix(1)
    words.replaceSubrange(at, with: [hint.replacing("_", with: " ") + (letters(end).isEmpty ? end : "")])
  }
  for hint in hints.sorted(by: { $0.count > $1.count }) {
    let want = letters(hint)
    for at in places(of: want, in: words.map { letters($0) }).reversed() { put(hint, at) }
    let split = { (s: String) in s.split(separator: " ").map { letters($0) } }
    // For each part of the sentence the likeliest guess, or the first one with the hint in it.
    let guess = parts.flatMap { part in split(part.first { !places(of: want, in: split($0)).isEmpty } ?? part[0]) }
    let longer = hints.map { letters($0) }.filter { $0.count > want.count }.flatMap { places(of: $0, in: guess) }
    for at in places(of: want, in: guess).reversed() {
      if longer.contains(where: { $0.contains(at.lowerBound) && $0.contains(at.upperBound) }) { continue }  // "Jarvis model" is one
      let said = words.map { letters($0) }
      let start = guess[..<at.lowerBound].joined().count
      let there = align(Array(said.joined()), Array(guess.joined())).places[start..<start + want.count]
      var n = 0, hit: [Int] = []  // the words with at least half their letters there
      for (i, w) in said.enumerated() where !w.isEmpty {
        if 2 * (min(n + w.count, there.last! + 1) - max(n, there.first!)) >= w.count { hit.append(i) }
        n += w.count
      }
      // A neighbour that both heard is not part of the hint: "Jar, is it" and "Jarvis is it".
      if hit.count > 1, at.upperBound + 1 < guess.count, said[hit.last!] == guess[at.upperBound + 1] { hit.removeLast() }
      if hit.count > 1, at.lowerBound > 0, said[hit.first!] == guess[at.lowerBound - 1] { hit.removeFirst() }
      guard let first = hit.first, let last = hit.last else { continue }
      // The run most like the hint, if need be with a word more or less at either end.
      let near = max(first - 1, 0)...min(last + 1, said.count - 1)
      let runs = near.flatMap { i in (i...near.upperBound).map { j in
        let old = Array(said[i...j].joined()), distance = align(old, want).distance, moved = abs(i - first) + abs(j - last)
        return (at: i...j, distance: distance, size: max(old.count, want.count), cost: (distance + moved, moved))
      } }
      let best = runs.min { $0.cost < $1.cost }!
      if Double(best.distance) <= 0.6 * Double(best.size) { put(hint, best.at) }
    }
  }
  return words.joined(separator: " ")
}

@main struct Ears {
  static func main() async throws {
    let name = CommandLine.arguments[1], file = CommandLine.arguments.dropFirst(2).first
    let begin = { (hints: [String]) in Task { try await prepare(name, hints) } }
    _ = try await begin([]).value([Int16](repeating: 0, count: 16000))  // the first run loads the models
    let (lines, send) = AsyncStream<Task<Line, any Error>>.makeStream()
    Thread.detachNewThread {
      var hints = file.map(read) ?? [], ready = begin(hints)
      func transcribe(_ piece: [Int16]) -> Task<Line, any Error> {
        let now = file.map(read) ?? []
        if now != hints { hints = now; ready = begin(now) }
        defer { ready = begin(now) }
        return Task { [ready] in try await ready.value(piece) }
      }
      var piece: [Int16] = [], quiet = 0, voiced = 0, line: Task<Line, any Error>?
      while true {
        let d = FileHandle.standardInput.readData(ofLength: step * 2)
        let chunk = d.withUnsafeBytes { Array($0.bindMemory(to: Int16.self)) }
        piece += chunk
        let rms = (chunk.reduce(0.0) { $0 + Double($1) * Double($1) } / Double(max(chunk.count, 1))).squareRoot()
        if rms > loud { voiced += 1; quiet = 0; line = nil } else { quiet += 1 }
        // It lost a last word now and then without the rest of the pause, so the quiet so far stands in for it.
        if voiced > 1 && quiet == early { line = transcribe(piece + piece.suffix((pause - early) * step)) }
        if voiced > 0 && (quiet >= pause || piece.count >= longest * step || d.isEmpty) {
          if voiced > 1 { send.yield(line ?? transcribe(piece)) }
          piece = []; voiced = 0; line = nil
        }
        if voiced == 0 { piece = piece.suffix(preroll * step) }
        if d.isEmpty { send.finish(); return }
      }
    }
    for await line in lines {
      let (text, guesses) = try await line.value
      if text.isEmpty && guesses.isEmpty { continue }
      FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: ["text": text, "guesses": guesses] as [String: Any]) + Data("\n".utf8))
    }
  }
}
