# ATM Software

A simple command-line ATM simulator written in C.

## Features

- 4-digit PIN login (3 attempts allowed)
- Check balance, withdraw, deposit, change PIN
- Input is validated: letters, negative amounts, zero, and more than two
  decimal places are rejected
- Money is stored as whole cents, so there are no rounding errors
- The account is saved to `atm_data.txt`, so the balance persists between runs

On the first run you are asked to choose a PIN, and the account starts with
$1,000.00.

## Build and run

With GCC (MinGW / MSYS2 on Windows, or Linux/macOS):

```sh
gcc -std=c99 -Wall -Wextra -o atm atm.c
./atm
```

With Clang:

```sh
clang -std=c99 -Wall -Wextra -o atm atm.c
./atm
```

To reset the account, delete `atm_data.txt`.

## Notes

This is a learning project, not real banking software. The PIN is stored in
plain text and is shown on screen as you type.
