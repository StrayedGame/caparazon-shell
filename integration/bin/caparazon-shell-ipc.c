/*
 * Cliente IPC directo de Caparazón (reemplaza a `quickshell ipc call`).
 *
 * Uso: caparazon-shell-ipc <target> <funcion> [argumentos...]
 *
 * `quickshell ipc call` arranca un proceso Qt completo (~70-115 ms) antes de
 * entregar el toggle del atajo. Este cliente escribe el StringCallCommand
 * (QDataStream) directamente al ipc.sock de la instancia viva: el coste baja
 * a ~1-2 ms. Si no hay socket, recurre al CLI para conservar el
 * comportamiento anterior.
 */

#define _GNU_SOURCE

#include <dirent.h>
#include <errno.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/un.h>
#include <unistd.h>

#ifndef PATH_MAX
#define PATH_MAX 4096
#endif

struct buffer {
    unsigned char *data;
    size_t len;
    size_t cap;
};

static int buffer_reserve(struct buffer *buf, size_t extra) {
    if (buf->len + extra <= buf->cap)
        return 0;
    size_t cap = buf->cap ? buf->cap : 256;
    while (cap < buf->len + extra)
        cap *= 2;
    unsigned char *data = realloc(buf->data, cap);
    if (!data)
        return -1;
    buf->data = data;
    buf->cap = cap;
    return 0;
}

static int buffer_bytes(struct buffer *buf, const void *data, size_t len) {
    if (buffer_reserve(buf, len) != 0)
        return -1;
    memcpy(buf->data + buf->len, data, len);
    buf->len += len;
    return 0;
}

static int buffer_u8(struct buffer *buf, unsigned char value) {
    return buffer_bytes(buf, &value, 1);
}

static int buffer_u32(struct buffer *buf, uint32_t value) {
    unsigned char bytes[4] = {
        (unsigned char)(value >> 24),
        (unsigned char)(value >> 16),
        (unsigned char)(value >> 8),
        (unsigned char)value
    };
    return buffer_bytes(buf, bytes, sizeof(bytes));
}

/* QString de QDataStream: longitud en bytes + UTF-16BE. */
static int buffer_qstring(struct buffer *buf, const char *text) {
    const unsigned char *src = (const unsigned char *)text;
    size_t offset = buf->len;
    if (buffer_u32(buf, 0) != 0)
        return -1;
    size_t bytes_start = buf->len;

    while (*src) {
        uint32_t codepoint;
        if (*src < 0x80) {
            codepoint = *src++;
        } else if ((*src & 0xE0) == 0xC0 && (src[1] & 0xC0) == 0x80) {
            codepoint = ((uint32_t)(src[0] & 0x1F) << 6)
                | (uint32_t)(src[1] & 0x3F);
            src += 2;
        } else if ((*src & 0xF0) == 0xE0 && (src[1] & 0xC0) == 0x80
                && (src[2] & 0xC0) == 0x80) {
            codepoint = ((uint32_t)(src[0] & 0x0F) << 12)
                | ((uint32_t)(src[1] & 0x3F) << 6)
                | (uint32_t)(src[2] & 0x3F);
            src += 3;
        } else if ((*src & 0xF8) == 0xF0 && (src[1] & 0xC0) == 0x80
                && (src[2] & 0xC0) == 0x80 && (src[3] & 0xC0) == 0x80) {
            codepoint = ((uint32_t)(src[0] & 0x07) << 18)
                | ((uint32_t)(src[1] & 0x3F) << 12)
                | ((uint32_t)(src[2] & 0x3F) << 6)
                | (uint32_t)(src[3] & 0x3F);
            src += 4;
        } else {
            codepoint = 0xFFFD;
            src += 1;
        }
        if (codepoint > 0x10FFFF)
            codepoint = 0xFFFD;

        if (codepoint <= 0xFFFF) {
            unsigned char pair[2] = {
                (unsigned char)(codepoint >> 8),
                (unsigned char)codepoint
            };
            if (buffer_bytes(buf, pair, 2) != 0)
                return -1;
        } else {
            uint32_t value = codepoint - 0x10000;
            uint16_t high = 0xD800 | (uint16_t)(value >> 10);
            uint16_t low = 0xDC00 | (uint16_t)(value & 0x3FF);
            unsigned char pairs[4] = {
                (unsigned char)(high >> 8), (unsigned char)high,
                (unsigned char)(low >> 8), (unsigned char)low
            };
            if (buffer_bytes(buf, pairs, 4) != 0)
                return -1;
        }
    }

    size_t byte_length = buf->len - bytes_start;
    if (byte_length > UINT32_MAX)
        return -1;
    uint32_t value = (uint32_t)byte_length;
    buf->data[offset] = (unsigned char)(value >> 24);
    buf->data[offset + 1] = (unsigned char)(value >> 16);
    buf->data[offset + 2] = (unsigned char)(value >> 8);
    buf->data[offset + 3] = (unsigned char)value;
    return 0;
}

static char *config_home(void) {
    const char *xdg = getenv("XDG_CONFIG_HOME");
    if (xdg && *xdg)
        return strdup(xdg);
    const char *home = getenv("HOME");
    if (!home || !*home)
        return NULL;
    size_t length = strlen(home) + strlen("/.config") + 1;
    char *result = malloc(length);
    if (!result)
        return NULL;
    snprintf(result, length, "%s/.config", home);
    return result;
}

static int shell_dir_valid(const char *dir) {
    if (!dir || !*dir)
        return 0;
    char path[PATH_MAX];
    int written = snprintf(path, sizeof(path), "%s/shell.qml", dir);
    return written > 0 && (size_t)written < sizeof(path) && access(path, R_OK) == 0;
}

static char *strip_launcher_suffix(char *value) {
    static const char suffix[] = "/scripts/caparazon-shell";
    size_t length = strlen(value);
    size_t suffix_length = sizeof(suffix) - 1;
    if (length > suffix_length
            && strcmp(value + length - suffix_length, suffix) == 0) {
        value[length - suffix_length] = '\0';
        return value;
    }
    return NULL;
}

static char *shell_dir_from_unit(const char *config) {
    char path[PATH_MAX];
    int written = snprintf(path, sizeof(path),
        "%s/systemd/user/caparazon-shell.service", config);
    if (written <= 0 || (size_t)written >= sizeof(path))
        return NULL;
    FILE *file = fopen(path, "r");
    if (!file)
        return NULL;
    char *line = NULL;
    size_t capacity = 0;
    char *result = NULL;
    while (getline(&line, &capacity, file) >= 0) {
        if (strncmp(line, "ExecStart=", 10) != 0)
            continue;
        char *value = line + 10;
        value[strcspn(value, "\r\n")] = '\0';
        char *copy = strdup(value);
        if (!copy)
            break;
        char *dir = strip_launcher_suffix(copy);
        if (dir && shell_dir_valid(dir))
            result = strdup(dir);
        free(copy);
        break;
    }
    free(line);
    fclose(file);
    return result;
}

static char *shell_dir_from_autostart(const char *config) {
    char path[PATH_MAX];
    int written = snprintf(path, sizeof(path),
        "%s/autostart/caparazon.desktop", config);
    if (written <= 0 || (size_t)written >= sizeof(path))
        return NULL;
    FILE *file = fopen(path, "r");
    if (!file)
        return NULL;
    char *line = NULL;
    size_t capacity = 0;
    char *result = NULL;
    while (getline(&line, &capacity, file) >= 0) {
        if (strncmp(line, "Exec=", 5) != 0)
            continue;
        char *value = line + 5;
        value[strcspn(value, "\r\n")] = '\0';
        char *quickshell = strstr(value, "quickshell");
        char *dash_p = strstr(value, "-p ");
        if (quickshell && dash_p && dash_p > quickshell) {
            char *dir = dash_p + 3;
            char *space = strpbrk(dir, " \t");
            if (space)
                *space = '\0';
            if (shell_dir_valid(dir)) {
                result = strdup(dir);
                break;
            }
        }
        char *copy = strdup(value);
        if (copy) {
            char *dir = strip_launcher_suffix(copy);
            if (dir && shell_dir_valid(dir)) {
                result = strdup(dir);
                free(copy);
                break;
            }
            free(copy);
        }
    }
    free(line);
    fclose(file);
    return result;
}

static char *find_shell_dir(void) {
    char *config = config_home();
    if (!config)
        return NULL;

    char *result = shell_dir_from_unit(config);
    if (!result)
        result = shell_dir_from_autostart(config);
    if (!result) {
        char path[PATH_MAX];
        int written = snprintf(path, sizeof(path),
            "%s/quickshell/caparazon", config);
        if (written > 0 && (size_t)written < sizeof(path)
                && shell_dir_valid(path))
            result = strdup(path);
    }
    free(config);
    return result;
}

static int process_matches_shell(pid_t pid, const char *shell_dir,
        const char *real_shell_dir) {
    char path[64];
    snprintf(path, sizeof(path), "/proc/%d/cmdline", (int)pid);
    FILE *file = fopen(path, "rb");
    if (!file)
        return 0;
    char *data = NULL;
    size_t length = 0;
    char chunk[1024];
    size_t read_bytes;
    while ((read_bytes = fread(chunk, 1, sizeof(chunk), file)) > 0) {
        char *grown = realloc(data, length + read_bytes);
        if (!grown) {
            free(data);
            fclose(file);
            return 0;
        }
        data = grown;
        memcpy(data + length, chunk, read_bytes);
        length += read_bytes;
    }
    fclose(file);
    if (!data)
        return 0;

    int count = 0;
    for (size_t i = 0; i < length; ++i) {
        if (data[i] == '\0')
            count++;
    }
    if (length == 0 || data[length - 1] != '\0')
        count++;
    char **argv = calloc((size_t)count + 1, sizeof(char *));
    if (!argv) {
        free(data);
        return 0;
    }
    int index = 0;
    size_t start = 0;
    for (size_t i = 0; i < length; ++i) {
        if (data[i] == '\0') {
            argv[index++] = data + start;
            start = i + 1;
        }
    }
    if (start < length)
        argv[index++] = data + start;

    int matches = 0;
    if (index > 0) {
        const char *base = strrchr(argv[0], '/');
        base = base ? base + 1 : argv[0];
        if (strcmp(base, "quickshell") == 0) {
            for (int i = 1; i + 1 < index; ++i) {
                if (strcmp(argv[i], "-p") != 0
                        && strcmp(argv[i], "--path") != 0)
                    continue;
                const char *value = argv[i + 1];
                if (strcmp(value, shell_dir) == 0) {
                    matches = 1;
                    break;
                }
                char resolved[PATH_MAX];
                if (realpath(value, resolved) && real_shell_dir
                        && strcmp(resolved, real_shell_dir) == 0) {
                    matches = 1;
                    break;
                }
            }
        }
    }
    free(argv);
    free(data);
    return matches;
}

static int find_socket(const char *shell_dir, char *out, size_t out_size) {
    const char *runtime = getenv("XDG_RUNTIME_DIR");
    char runtime_fallback[64];
    if (!runtime || !*runtime) {
        snprintf(runtime_fallback, sizeof(runtime_fallback),
            "/run/user/%u", (unsigned)getuid());
        runtime = runtime_fallback;
    }
    char by_pid[PATH_MAX];
    int written = snprintf(by_pid, sizeof(by_pid),
        "%s/quickshell/by-pid", runtime);
    if (written <= 0 || (size_t)written >= sizeof(by_pid))
        return 0;

    DIR *dir = opendir(by_pid);
    if (!dir)
        return 0;
    char real_shell[PATH_MAX];
    const char *real_shell_dir = realpath(shell_dir, real_shell)
        ? real_shell : NULL;

    pid_t best_pid = -1;
    struct dirent *entry;
    while ((entry = readdir(dir)) != NULL) {
        char *end = NULL;
        long value = strtol(entry->d_name, &end, 10);
        if (!end || *end != '\0' || value <= 0)
            continue;
        pid_t pid = (pid_t)value;
        if (pid <= best_pid)
            continue;
        if (!process_matches_shell(pid, shell_dir, real_shell_dir))
            continue;
        char socket_path[PATH_MAX];
        written = snprintf(socket_path, sizeof(socket_path),
            "%s/%s/ipc.sock", by_pid, entry->d_name);
        if (written <= 0 || (size_t)written >= sizeof(socket_path))
            continue;
        struct stat status;
        if (stat(socket_path, &status) != 0 || !S_ISSOCK(status.st_mode))
            continue;
        best_pid = pid;
    }
    closedir(dir);
    if (best_pid < 0)
        return 0;
    written = snprintf(out, out_size, "%s/%d/ipc.sock", by_pid, (int)best_pid);
    return written > 0 && (size_t)written < out_size;
}

static int build_message(struct buffer *buf, int argc, char **argv) {
    if (buffer_u8(buf, 3) != 0)
        return -1;
    if (buffer_qstring(buf, argv[1]) != 0)
        return -1;
    if (buffer_qstring(buf, argv[2]) != 0)
        return -1;
    uint32_t count = argc > 3 ? (uint32_t)(argc - 3) : 0;
    if (buffer_u32(buf, count) != 0)
        return -1;
    for (int i = 3; i < argc; ++i) {
        if (buffer_qstring(buf, argv[i]) != 0)
            return -1;
    }
    return 0;
}

static int send_to_socket(const char *socket_path, const struct buffer *message) {
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0)
        return -1;
    struct sockaddr_un address;
    memset(&address, 0, sizeof(address));
    address.sun_family = AF_UNIX;
    if (strlen(socket_path) >= sizeof(address.sun_path)) {
        close(fd);
        return -1;
    }
    strncpy(address.sun_path, socket_path, sizeof(address.sun_path) - 1);
    if (connect(fd, (struct sockaddr *)&address, sizeof(address)) != 0) {
        close(fd);
        return -1;
    }
    size_t offset = 0;
    while (offset < message->len) {
        ssize_t sent = send(fd, message->data + offset,
            message->len - offset, MSG_NOSIGNAL);
        if (sent < 0) {
            if (errno == EINTR)
                continue;
            close(fd);
            return -1;
        }
        offset += (size_t)sent;
    }
    close(fd);
    return 0;
}

static int exec_fallback(const char *shell_dir, int argc, char **argv) {
    const char *program = "quickshell";
    char **args = calloc((size_t)argc + 5, sizeof(char *));
    if (!args) {
        perror("caparazon-shell-ipc");
        return 1;
    }
    int index = 0;
    args[index++] = (char *)program;
    args[index++] = "-p";
    args[index++] = (char *)shell_dir;
    args[index++] = "ipc";
    args[index++] = "call";
    for (int i = 1; i < argc; ++i)
        args[index++] = argv[i];
    args[index] = NULL;
    execvp(program, args);
    fprintf(stderr, "caparazon-shell-ipc: no pude ejecutar quickshell: %s\n",
        strerror(errno));
    free(args);
    return 127;
}

int main(int argc, char **argv) {
    if (argc < 3) {
        fprintf(stderr,
            "uso: caparazon-shell-ipc <menu|menu2|power> <abrir|cerrar|alternar> [categoria]\n");
        return 2;
    }

    char *shell_dir = find_shell_dir();
    if (!shell_dir) {
        fprintf(stderr, "caparazon-shell-ipc: no encuentro la shell de Caparazon\n");
        return 1;
    }

    int status = 0;
    struct buffer message = {0};
    if (build_message(&message, argc, argv) == 0) {
        char socket_path[PATH_MAX];
        if (find_socket(shell_dir, socket_path, sizeof(socket_path))
                && send_to_socket(socket_path, &message) == 0) {
            free(message.data);
            free(shell_dir);
            return 0;
        }
    }
    free(message.data);
    status = exec_fallback(shell_dir, argc, argv);
    free(shell_dir);
    return status;
}
