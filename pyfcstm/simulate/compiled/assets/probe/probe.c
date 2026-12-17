#ifdef _WIN32
__declspec(dllexport)
#endif
int fc_width(void) { return (int)sizeof(void *); }
