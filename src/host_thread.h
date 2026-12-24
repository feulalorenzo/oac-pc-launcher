// A host thread with an 8 MB stack. macOS gives std::thread 512 KB, too little to translate and run guest code;
// on the other systems this is std::thread.
#pragma once
#include <thread>
#ifdef __APPLE__
#include <functional>
#include <pthread.h>
class HostThread {
    pthread_t t{}; bool on = false;
public:
    HostThread() = default;
    template <class F> explicit HostThread(F f) {
        auto* fn = new std::function<void()>(std::move(f));
        pthread_attr_t a; pthread_attr_init(&a); pthread_attr_setstacksize(&a, 8u << 20);
        on = pthread_create(&t, &a, [](void* p) -> void* {
            auto* g = static_cast<std::function<void()>*>(p); (*g)(); delete g; return nullptr; }, fn) == 0;
        pthread_attr_destroy(&a);
        if (!on) { delete fn; throw std::system_error(EAGAIN, std::generic_category(), "pthread_create"); }
    }
    HostThread(HostThread&& o) noexcept { *this = std::move(o); }
    HostThread& operator=(HostThread&& o) noexcept { t = o.t; on = o.on; o.on = false; return *this; }
    bool joinable() const { return on; }
    void join() { pthread_join(t, nullptr); on = false; }
    void detach() { pthread_detach(t); on = false; }
};
#else
using HostThread = std::thread;
#endif
