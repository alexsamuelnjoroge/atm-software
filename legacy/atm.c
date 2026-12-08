/*
 * Simple ATM simulator.
 *
 * - Money is stored as whole cents (long long) to avoid floating-point errors.
 * - All input is read line by line and validated, so bad input can't break
 *   the program.
 * - The account (PIN + balance) is saved to DATA_FILE after every change.
 */

#include <ctype.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define DATA_FILE             "atm_data.txt"
#define DATA_FILE_TMP         "atm_data.txt.tmp"
#define PIN_LENGTH            4
#define MAX_PIN_ATTEMPTS      3
#define STARTING_BALANCE      100000LL   /* $1,000.00 */
#define MAX_TRANSACTION_CENTS 1000000LL  /* $10,000.00 per transaction */
#define LINE_SIZE             128

typedef struct {
    char pin[PIN_LENGTH + 1];
    long long balance_cents;
} Account;

enum { READ_EOF = 0, READ_OK = 1, READ_TOO_LONG = -1 };

/* ---------- Input helpers ---------- */

/* Reads one line from stdin into buf, without the trailing newline.
 * Returns READ_OK, READ_EOF, or READ_TOO_LONG (rest of line is discarded). */
static int read_line(char *buf, size_t size)
{
    if (fgets(buf, (int)size, stdin) == NULL)
        return READ_EOF;

    size_t len = strlen(buf);
    if (len > 0 && buf[len - 1] == '\n') {
        buf[--len] = '\0';
        if (len > 0 && buf[len - 1] == '\r')
            buf[--len] = '\0';
        return READ_OK;
    }

    /* No newline: either EOF on the last line, or the line was too long. */
    int c = getchar();
    if (c == EOF)
        return READ_OK;
    while (c != '\n' && c != EOF)
        c = getchar();
    return READ_TOO_LONG;
}

/* Removes leading and trailing whitespace in place; returns the start. */
static char *trim(char *s)
{
    while (isspace((unsigned char)*s))
        s++;
    char *end = s + strlen(s);
    while (end > s && isspace((unsigned char)end[-1]))
        end--;
    *end = '\0';
    return s;
}

/* Parses a whole positive integer made only of digits (e.g. a menu choice). */
static int parse_int(const char *s, int *out)
{
    if (*s == '\0' || strlen(s) > 6)
        return 0;
    for (const char *p = s; *p; p++)
        if (!isdigit((unsigned char)*p))
            return 0;
    *out = atoi(s);
    return 1;
}

/* Parses an amount such as "20", "20.5", "20.50" or "$20.50" into cents.
 * Rejects negatives, more than two decimal places, and anything else. */
static int parse_amount(const char *s, long long *out_cents)
{
    long long dollars = 0, cents = 0;
    int int_digits = 0, frac_digits = 0;

    if (*s == '$')
        s++;
    while (isdigit((unsigned char)*s)) {
        if (++int_digits > 9)
            return 0;
        dollars = dollars * 10 + (*s - '0');
        s++;
    }
    if (*s == '.') {
        s++;
        while (isdigit((unsigned char)*s)) {
            if (++frac_digits > 2)
                return 0;
            cents = cents * 10 + (*s - '0');
            s++;
        }
        if (frac_digits == 1)
            cents *= 10;
    }
    if (*s != '\0' || (int_digits == 0 && frac_digits == 0))
        return 0;

    *out_cents = dollars * 100 + cents;
    return 1;
}

static int is_valid_pin(const char *s)
{
    if (strlen(s) != PIN_LENGTH)
        return 0;
    for (int i = 0; i < PIN_LENGTH; i++)
        if (!isdigit((unsigned char)s[i]))
            return 0;
    return 1;
}

/* Prints a prompt and reads a trimmed line into buf.
 * Returns a pointer into buf, or NULL on end of input. */
static char *prompt_line(const char *prompt, char *buf, size_t size)
{
    for (;;) {
        printf("%s", prompt);
        fflush(stdout);
        int r = read_line(buf, size);
        if (r == READ_EOF)
            return NULL;
        if (r == READ_OK)
            return trim(buf);
        printf("Input too long, please try again.\n");
    }
}

/* Asks for a valid 4-digit PIN. Returns 1 on success, 0 on end of input. */
static int prompt_pin(const char *prompt, char out[PIN_LENGTH + 1])
{
    char buf[LINE_SIZE];
    for (;;) {
        char *s = prompt_line(prompt, buf, sizeof buf);
        if (s == NULL)
            return 0;
        if (is_valid_pin(s)) {
            strcpy(out, s);
            return 1;
        }
        printf("A PIN must be exactly %d digits.\n", PIN_LENGTH);
    }
}

/* Asks for a positive amount up to the per-transaction limit.
 * Returns 1 with the amount, or 0 if the user cancelled (blank line) or
 * input ended. */
static int prompt_amount(const char *prompt, long long *out_cents)
{
    char buf[LINE_SIZE];
    for (;;) {
        char *s = prompt_line(prompt, buf, sizeof buf);
        if (s == NULL || *s == '\0')
            return 0;

        long long cents;
        if (!parse_amount(s, &cents))
            printf("Please enter a valid amount, e.g. 20 or 20.50.\n");
        else if (cents == 0)
            printf("The amount must be greater than zero.\n");
        else if (cents > MAX_TRANSACTION_CENTS)
            printf("The maximum per transaction is $%lld.%02lld.\n",
                   MAX_TRANSACTION_CENTS / 100, MAX_TRANSACTION_CENTS % 100);
        else {
            *out_cents = cents;
            return 1;
        }
    }
}

static void print_money(long long cents)
{
    printf("$%lld.%02lld", cents / 100, cents % 100);
}

/* ---------- Persistence ---------- */

/* Returns 1 if loaded, 0 if the file doesn't exist, -1 if it is invalid. */
static int load_account(Account *acc)
{
    FILE *f = fopen(DATA_FILE, "r");
    if (f == NULL)
        return 0;

    char pin[LINE_SIZE];
    long long balance;
    int ok = fscanf(f, "%127s %lld", pin, &balance) == 2
             && is_valid_pin(pin) && balance >= 0;
    fclose(f);
    if (!ok)
        return -1;

    strcpy(acc->pin, pin);
    acc->balance_cents = balance;
    return 1;
}

/* Writes to a temporary file first so a failed write can't corrupt the
 * existing data. Returns 1 on success. */
static int save_account(const Account *acc)
{
    FILE *f = fopen(DATA_FILE_TMP, "w");
    if (f == NULL)
        return 0;
    int ok = fprintf(f, "%s %lld\n", acc->pin, acc->balance_cents) > 0;
    if (fclose(f) != 0)
        ok = 0;
    if (!ok) {
        remove(DATA_FILE_TMP);
        return 0;
    }
    remove(DATA_FILE); /* rename() can't overwrite an existing file on Windows */
    return rename(DATA_FILE_TMP, DATA_FILE) == 0;
}

/* ---------- ATM actions ---------- */

/* First run: let the user choose a PIN. Returns 1 on success. */
static int setup_account(Account *acc)
{
    char pin[PIN_LENGTH + 1], confirm[PIN_LENGTH + 1];

    printf("No account found. Let's set one up.\n");
    for (;;) {
        if (!prompt_pin("Choose a 4-digit PIN: ", pin) ||
            !prompt_pin("Confirm your PIN: ", confirm))
            return 0;
        if (strcmp(pin, confirm) == 0)
            break;
        printf("PINs did not match, please try again.\n");
    }

    strcpy(acc->pin, pin);
    acc->balance_cents = STARTING_BALANCE;
    if (!save_account(acc)) {
        printf("Error: could not save account to %s.\n", DATA_FILE);
        return 0;
    }
    printf("Account created with a starting balance of ");
    print_money(acc->balance_cents);
    printf(".\n");
    return 1;
}

/* Returns 1 if the correct PIN was entered within the allowed attempts. */
static int login(const Account *acc)
{
    char pin[PIN_LENGTH + 1];
    for (int attempt = 1; attempt <= MAX_PIN_ATTEMPTS; attempt++) {
        if (!prompt_pin("Enter your PIN: ", pin))
            return 0;
        if (strcmp(pin, acc->pin) == 0)
            return 1;
        int left = MAX_PIN_ATTEMPTS - attempt;
        if (left > 0)
            printf("Incorrect PIN. %d attempt%s left.\n", left, left == 1 ? "" : "s");
    }
    printf("Too many incorrect attempts. Your card has been retained.\n");
    return 0;
}

static void check_balance(const Account *acc)
{
    printf("Your balance is ");
    print_money(acc->balance_cents);
    printf("\n");
}

static void withdraw(Account *acc)
{
    long long amount;
    if (!prompt_amount("Enter the amount to withdraw (blank to cancel): ", &amount)) {
        printf("Withdrawal cancelled.\n");
        return;
    }
    if (amount > acc->balance_cents) {
        printf("Insufficient balance.\n");
        return;
    }

    acc->balance_cents -= amount;
    if (!save_account(acc)) {
        acc->balance_cents += amount;
        printf("Error: could not save the transaction. No money was withdrawn.\n");
        return;
    }
    printf("Please take your cash. Your new balance is ");
    print_money(acc->balance_cents);
    printf("\n");
}

static void deposit(Account *acc)
{
    long long amount;
    if (!prompt_amount("Enter the amount to deposit (blank to cancel): ", &amount)) {
        printf("Deposit cancelled.\n");
        return;
    }
    if (acc->balance_cents > LLONG_MAX - amount) {
        printf("Deposit rejected: balance would be too large.\n");
        return;
    }

    acc->balance_cents += amount;
    if (!save_account(acc)) {
        acc->balance_cents -= amount;
        printf("Error: could not save the transaction. No money was deposited.\n");
        return;
    }
    printf("Your new balance is ");
    print_money(acc->balance_cents);
    printf("\n");
}

static void change_pin(Account *acc)
{
    char current[PIN_LENGTH + 1], pin[PIN_LENGTH + 1], confirm[PIN_LENGTH + 1];

    if (!prompt_pin("Enter your current PIN: ", current))
        return;
    if (strcmp(current, acc->pin) != 0) {
        printf("Incorrect PIN. PIN not changed.\n");
        return;
    }
    if (!prompt_pin("Enter a new 4-digit PIN: ", pin) ||
        !prompt_pin("Confirm the new PIN: ", confirm))
        return;
    if (strcmp(pin, confirm) != 0) {
        printf("PINs did not match. PIN not changed.\n");
        return;
    }

    char old[PIN_LENGTH + 1];
    strcpy(old, acc->pin);
    strcpy(acc->pin, pin);
    if (!save_account(acc)) {
        strcpy(acc->pin, old);
        printf("Error: could not save the new PIN. PIN not changed.\n");
        return;
    }
    printf("PIN changed successfully.\n");
}

/* ---------- Main ---------- */

int main(void)
{
    Account acc;

    printf("Welcome to the ATM\n");

    int loaded = load_account(&acc);
    if (loaded < 0) {
        printf("Error: %s is invalid or corrupted.\n", DATA_FILE);
        return 1;
    }
    if (loaded == 0) {
        if (!setup_account(&acc))
            return 1;
    } else if (!login(&acc)) {
        return 1;
    }

    char buf[LINE_SIZE];
    for (;;) {
        printf("\nChoose an option:\n");
        printf("1. Check Balance\n");
        printf("2. Withdraw Money\n");
        printf("3. Deposit Money\n");
        printf("4. Change PIN\n");
        printf("5. Exit\n");

        char *s = prompt_line("> ", buf, sizeof buf);
        if (s == NULL)
            break; /* end of input: treat as exit */

        int option;
        if (!parse_int(s, &option)) {
            printf("Invalid option, please enter a number from 1 to 5.\n");
            continue;
        }

        switch (option) {
        case 1: check_balance(&acc); break;
        case 2: withdraw(&acc);      break;
        case 3: deposit(&acc);       break;
        case 4: change_pin(&acc);    break;
        case 5:
            printf("Thank you for using the ATM\n");
            return 0;
        default:
            printf("Invalid option, please enter a number from 1 to 5.\n");
            break;
        }
    }

    printf("\nThank you for using the ATM\n");
    return 0;
}
