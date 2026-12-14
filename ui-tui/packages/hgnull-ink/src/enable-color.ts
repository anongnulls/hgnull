import chalk from 'chalk'

// Ensure Ink's chalk emits 24-bit RGB SGR escapes even on non-TTY test streams
// unless NO_COLOR is set or Apple Terminal downgrading applies.
if (
  !('NO_COLOR' in process.env) &&
  process.env.TERM_PROGRAM !== 'Apple_Terminal' &&
  chalk.level === 0
) {
  chalk.level = 3
}
export {}
