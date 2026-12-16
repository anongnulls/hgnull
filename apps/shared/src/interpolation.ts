// A command needs at least one character and cannot cross a line break.
// Once a candidate fails, later openers on the same line cannot close either.
export function* interpolations(text: string) {
  let start = -1

  for (let i = 0; i < text.length; i++) {
    const char = text[i]

    if (char === '\n' || char === '\r' || char === '\u2028' || char === '\u2029') {
      start = -1
    } else if (start < 0 && char === '{' && text[i + 1] === '!') {
      start = i
    } else if (start >= 0 && i > start + 2 && char === '}') {
      yield { command: text.slice(start + 2, i), end: i + 1, start }
      start = -1
    }
  }
}

export const hasInterpolation = (text: string) => !interpolations(text).next().done
