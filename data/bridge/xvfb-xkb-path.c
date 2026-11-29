#include <dlfcn.h>
#include <stdlib.h>

__attribute__((constructor))
static void set_xkb_bin_directory(void) {
    const char *directory = getenv("FGC_XKB_BIN");
    const char **xkb_bin = dlsym(RTLD_DEFAULT, "XkbBinDirectory");
    if (directory != NULL && xkb_bin != NULL)
        *xkb_bin = directory;
}
