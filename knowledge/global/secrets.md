# Handling secrets in code and tests

- Never write a real credential in code, configuration, tests, fixtures or logs. Read it from the environment or a secret store at run time.
- Configuration files hold references, not values: `env://VAR` or `secret://name`.
- Commit `.env.example` with placeholder values; never commit `.env`.
- Tests that need a key-shaped value should assemble it at run time, or mark the line with `sads:allow-secret` and say why. Scanners treat literal key formats as leaks.
- Error messages and logs name the variable that is missing, never its value.
- If a secret was committed, rotating it is the fix. Removing it from history is not enough, because copies already exist.
