#include <stdio.h>
#include <string.h>
#include <stdlib.h>

static void print_help(void) {
    printf("Usage: pnp \"string\"\n");
    printf("\n");
    printf("Converts a paper title into a filename-safe string by replacing\n");
    printf("all spaces and newlines with underscores.\n");
    printf("\n");
    printf("Example:\n");
    printf("  pnp \"My Paper Title\"  ->  My_Paper_Title\n");
    printf("\n");
    printf("Options:\n");
    printf("  -h, --help  Show this help message and exit\n");
}

int main(int argc, char *argv[]) {
    if (argc == 1 ||
        (argc == 2 && (strcmp(argv[1], "-h") == 0 || strcmp(argv[1], "--help") == 0))) {
        print_help();
        return 0;
    }

    if (argc != 2) {
        fprintf(stderr, "Usage: pnp \"string\"\n");
        return 1;
    }

    char *input = argv[1];

    /* Replace every space or newline character with an underscore so the input
       string becomes a valid filename (e.g. "My Paper Title" -> "My_Paper_Title"). */
    for (int i = 0; input[i] != '\0'; i++) {
        if (input[i] == ' ' || input[i] == '\n')
            input[i] = '_';
    }

    printf("%s\n", input);
    return 0;
}
