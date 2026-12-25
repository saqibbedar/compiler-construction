// Runtime support for C++ generated from C--: text, Python-style arithmetic and runtime errors.
// Functions that can fail take the C-- line number first, so the error can name it.
#pragma once

#include <cerrno>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <functional>
#include <initializer_list>
#include <limits>
#include <memory>
#include <new>
#include <optional>
#include <string>
#include <tuple>
#include <type_traits>
#include <unordered_map>
#include <utility>
#include <vector>

#ifdef _WIN32
#define NOMINMAX
#define WIN32_LEAN_AND_MEAN
#include <fcntl.h>
#include <io.h>
#include <windows.h>
#else
#include <unistd.h>
#endif

namespace cmm {

// ------------------------------------------------------------ runtime errors

struct RuntimeError {
    int line;
    std::string message;
};

[[noreturn]] inline void fail(int line, std::string message) {
    throw RuntimeError{line, std::move(message)};
}

// Counts nested calls, so endless recursion gives an error and not a crash
struct CallGuard {
    static inline int depth = 0;
    explicit CallGuard(int line) {
        if (depth >= 10000) fail(line, "too much recursion (10000 calls inside each other)");
        ++depth;
    }
    ~CallGuard() { --depth; }
    CallGuard(const CallGuard&) = delete;
};

// Runs a piece of a long function as a function of its own (see LONG_FUNCTION in generator.py)
#ifdef _MSC_VER
#define CMM_SEPARATE __declspec(noinline)
#else
#define CMM_SEPARATE __attribute__((noinline))
#endif
template <class Piece>
CMM_SEPARATE auto step(const Piece& piece) { return piece(); }

// ----------------------------------------------------------------------- text

inline std::string str(const std::string& value) { return value; }
inline std::string str(std::int64_t value) { return std::to_string(value); }
inline std::string str(bool value) { return value ? "true" : "false"; }

// The shortest digits that read back as the same number, laid out as in Python: 0.1, 5.0, 1e+16
inline std::string str(double value) {
    if (std::isnan(value)) return "nan";
    if (std::isinf(value)) return value < 0 ? "-inf" : "inf";
    char text[40];
    for (int precision = 0; precision <= 16; ++precision) {
        std::snprintf(text, sizeof text, "%.*e", precision, value);
        if (std::strtod(text, nullptr) == value) break;
    }
    const std::string shortest = text;  // such as -1.25e+02
    const std::size_t e = shortest.find('e');
    const int exponent = std::atoi(shortest.c_str() + e + 1);
    if (exponent < -4 || exponent >= 16) return shortest;

    const bool negative = shortest[0] == '-';
    std::string digits;
    for (std::size_t i = negative; i < e; ++i)
        if (shortest[i] != '.') digits += shortest[i];
    if (exponent < 0) {
        digits = "0." + std::string(-exponent - 1, '0') + digits;
    } else {
        const std::size_t whole = exponent + 1;
        if (digits.size() < whole) digits.append(whole - digits.size(), '0');
        digits.insert(whole, ".");
        if (digits.back() == '.') digits += '0';
    }
    return negative ? "-" + digits : digits;
}

inline std::string join(std::initializer_list<std::string> parts) {
    std::string result;
    for (const auto& part : parts) result += part;
    return result;
}

inline std::string repeat(int line, const std::string& text, std::int64_t count) {
    std::string result;
    if (count <= 0 || text.empty()) return result;
    if (static_cast<std::uint64_t>(count) > result.max_size() / text.size()) fail(line, "this text is too long");
    result.reserve(text.size() * static_cast<std::size_t>(count));
    for (std::int64_t i = 0; i < count; ++i) result += text;
    return result;
}

// The characters of a UTF-8 text, each as its own string
inline std::vector<std::string> characters(const std::string& text) {
    std::vector<std::string> result;
    for (char byte : text) {
        const bool continues = (static_cast<unsigned char>(byte) & 0xC0) == 0x80;
        if (continues && !result.empty()) result.back() += byte;
        else result.emplace_back(1, byte);
    }
    return result;
}

inline std::int64_t length(const std::string& text) {
    std::int64_t count = 0;
    for (char byte : text) count += (static_cast<unsigned char>(byte) & 0xC0) != 0x80;
    return count;
}

// ----------------------------------------------------------------- arithmetic

constexpr std::int64_t MAX_INT = std::numeric_limits<std::int64_t>::max();
constexpr std::int64_t MIN_INT = std::numeric_limits<std::int64_t>::min();

[[noreturn]] inline void too_large(int line) { fail(line, "the result is too large for 'int'"); }

inline std::int64_t add(int line, std::int64_t a, std::int64_t b) {
    if (b > 0 ? a > MAX_INT - b : a < MIN_INT - b) too_large(line);
    return a + b;
}

inline std::int64_t subtract(int line, std::int64_t a, std::int64_t b) {
    if (b < 0 ? a > MAX_INT + b : a < MIN_INT + b) too_large(line);
    return a - b;
}

inline std::int64_t multiply(int line, std::int64_t a, std::int64_t b) {
#if defined(__GNUC__) || defined(__clang__)
    std::int64_t result;
    if (__builtin_mul_overflow(a, b, &result)) too_large(line);
    return result;
#else
    if (a > 0 ? (b > 0 ? a > MAX_INT / b : b < MIN_INT / a)
              : (b > 0 ? a < MIN_INT / b : a != 0 && b < MAX_INT / a)) too_large(line);
    return a * b;
#endif
}

inline std::int64_t negate(int line, std::int64_t a) { return subtract(line, 0, a); }

inline double divide(int line, double a, double b) {
    if (b == 0) fail(line, "division by zero");
    return a / b;
}

// Rounds down, so -7 // 2 is -4
inline std::int64_t floor_divide(int line, std::int64_t a, std::int64_t b) {
    if (b == 0) fail(line, "division by zero");
    if (b == -1) return negate(line, a);
    const std::int64_t result = a / b;
    return (a % b != 0 && (a < 0) != (b < 0)) ? result - 1 : result;
}

// The result has the sign of b, so -7 % 3 is 2
inline std::int64_t modulo(int line, std::int64_t a, std::int64_t b) {
    if (b == 0) fail(line, "division by zero");
    if (b == -1) return 0;
    const std::int64_t rest = a % b;
    return (rest != 0 && (rest < 0) != (b < 0)) ? rest + b : rest;
}

inline double modulo(int line, double a, double b) {
    if (b == 0) fail(line, "division by zero");
    const double rest = std::fmod(a, b);
    if (rest == 0) return std::copysign(0.0, b);
    return (rest < 0) != (b < 0) ? rest + b : rest;
}

inline double floor_divide(int line, double a, double b) {
    if (b == 0) fail(line, "division by zero");
    const double rest = std::fmod(a, b);
    double result = (a - rest) / b;
    if (rest != 0 && (rest < 0) != (b < 0)) result -= 1;
    if (result == 0) return std::copysign(0.0, a / b);
    const double rounded = std::floor(result);
    return result - rounded > 0.5 ? rounded + 1 : rounded;
}

inline std::int64_t power(int line, std::int64_t base, std::int64_t exponent) {
    if (exponent < 0) fail(line, "a negative power needs a 'float' base, such as 2.0 ** -1");
    std::int64_t result = 1;
    while (true) {
        if (exponent % 2 == 1) result = multiply(line, result, base);
        exponent /= 2;
        if (exponent == 0) return result;
        base = multiply(line, base, base);
    }
}

inline double power(int line, double base, double exponent) {
    if (base == 0 && exponent < 0) fail(line, "division by zero");
    if (base < 0 && std::isfinite(base) && std::isfinite(exponent) && exponent != std::floor(exponent))
        fail(line, "a negative number cannot have a fractional power");
    return std::pow(base, exponent);
}

// ---------------------------------------------------------------- conversions

inline std::string trim(const std::string& text) {
    const char* spaces = " \t\r\n\v\f";
    const std::size_t start = text.find_first_not_of(spaces);
    return start == std::string::npos ? "" : text.substr(start, text.find_last_not_of(spaces) - start + 1);
}

inline std::int64_t to_int(int, std::int64_t value) { return value; }
inline std::int64_t to_int(int, bool value) { return value; }

inline std::int64_t to_int(int line, double value) {
    if (!(value >= -9223372036854775808.0 && value < 9223372036854775808.0))
        fail(line, "cannot convert " + str(value) + " to int");
    return static_cast<std::int64_t>(value);
}

inline std::int64_t to_int(int line, const std::string& text) {
    const std::string number = trim(text);
    const std::size_t sign = !number.empty() && (number[0] == '-' || number[0] == '+');
    if (number.size() == sign || number.find_first_not_of("0123456789", sign) != std::string::npos)
        fail(line, "cannot convert \"" + text + "\" to int");
    errno = 0;
    const long long value = std::strtoll(number.c_str(), nullptr, 10);
    if (errno == ERANGE) fail(line, "\"" + text + "\" is too large for 'int'");
    return value;
}

inline double to_float(int, double value) { return value; }
inline double to_float(int, std::int64_t value) { return static_cast<double>(value); }
inline double to_float(int, bool value) { return value; }

inline double to_float(int line, const std::string& text) {
    const std::string number = trim(text);
    char* end = nullptr;
    const double value = std::strtod(number.c_str(), &end);
    if (number.empty() || end != number.c_str() + number.size() ||
        number.find_first_not_of("0123456789+-.eE") != std::string::npos)
        fail(line, "cannot convert \"" + text + "\" to float");
    return value;
}

inline bool to_bool(int, bool value) { return value; }
inline bool to_bool(int, std::int64_t value) { return value != 0; }
inline bool to_bool(int, double value) { return value != 0; }
inline bool to_bool(int, const std::string& value) { return !value.empty(); }

// ---------------------------------------------------------------------- loops

// The numbers of a..b or range(start, stop, step), without storing them
class Range {
public:
    struct Iterator {
        std::uint64_t value, step, left;
        std::int64_t operator*() const { return static_cast<std::int64_t>(value); }
        void operator++() { value += step; --left; }
        bool operator!=(const Iterator& other) const { return left != other.left; }
    };

    Range(int line, std::int64_t start, std::int64_t stop, std::int64_t step = 1) : start_(start), step_(step) {
        if (step == 0) fail(line, "the step of a range cannot be 0");
        const std::uint64_t from = start, to = stop, by = step;
        if (step > 0 && start < stop) count_ = (to - from - 1) / by + 1;
        if (step < 0 && start > stop) count_ = (from - to - 1) / (0 - by) + 1;
    }
    Iterator begin() const { return {static_cast<std::uint64_t>(start_), static_cast<std::uint64_t>(step_), count_}; }
    Iterator end() const { return {0, 0, 0}; }

private:
    std::int64_t start_, step_;
    std::uint64_t count_ = 0;
};

// ---------------------------------------------------------- lists and dicts

// Copies of a List or Dict share the same items, as in Python
template <class T>
struct List {
    // std::vector<bool> packs its items, which makes them behave unlike other types
    using Item = std::conditional_t<std::is_same_v<T, bool>, unsigned char, T>;
    std::shared_ptr<std::vector<Item>> items = std::make_shared<std::vector<Item>>();

    std::int64_t size() const { return static_cast<std::int64_t>(items->size()); }
};

template <class T>
struct Hash {
    std::size_t operator()(const T& value) const { return std::hash<T>()(value); }
};

template <class... T>
struct Hash<std::tuple<T...>> {
    std::size_t operator()(const std::tuple<T...>& value) const {
        std::size_t result = 17;
        std::apply([&](const T&... item) { ((result = result * 1000003 ^ Hash<T>()(item)), ...); }, value);
        return result;
    }
};

// Keeps its keys in the order they were added
template <class K, class V>
struct Dict {
    struct Data {
        std::vector<std::pair<K, V>> entries;
        std::unordered_map<K, std::size_t, Hash<K>> positions;
    };
    std::shared_ptr<Data> data = std::make_shared<Data>();

    std::int64_t size() const { return static_cast<std::int64_t>(data->entries.size()); }

    void put(const K& key, const V& value) const {
        const auto [found, is_new] = data->positions.try_emplace(key, data->entries.size());
        if (is_new) data->entries.emplace_back(key, value);
        else data->entries[found->second].second = value;
    }
};

template <class T>
List<T> make_list(std::initializer_list<T> items) {
    List<T> result;
    result.items->assign(items.begin(), items.end());
    return result;
}

template <class K, class V>
Dict<K, V> make_dict(std::initializer_list<std::pair<K, V>> entries) {
    Dict<K, V> result;
    for (const auto& [key, value] : entries) result.put(key, value);
    return result;
}

inline List<std::int64_t> to_list(const Range& range) {
    List<std::int64_t> result;
    for (auto number : range) result.items->push_back(number);
    return result;
}

template <class T>
bool operator==(const List<T>& a, const List<T>& b) { return *a.items == *b.items; }

template <class K, class V>
bool operator==(const Dict<K, V>& a, const Dict<K, V>& b) {
    if (a.size() != b.size()) return false;
    for (const auto& [key, value] : a.data->entries) {
        const auto found = b.data->positions.find(key);
        if (found == b.data->positions.end() || !(b.data->entries[found->second].second == value)) return false;
    }
    return true;
}

// ----------------------------------------------------- collections as text

// Inside a collection, text is shown in quotes, as in Python
inline std::string quoted(const std::string& text) {
    const char quote = text.find('\'') != std::string::npos && text.find('"') == std::string::npos ? '"' : '\'';
    std::string result(1, quote);
    for (char c : text) {
        const unsigned char byte = static_cast<unsigned char>(c);
        if (c == quote || c == '\\') (result += '\\') += c;
        else if (c == '\n') result += "\\n";
        else if (c == '\r') result += "\\r";
        else if (c == '\t') result += "\\t";
        else if (byte < 32 || byte == 127) {
            char code[5];
            std::snprintf(code, sizeof code, "\\x%02x", static_cast<unsigned>(byte));
            result += code;
        } else result += c;
    }
    return result + quote;
}

// Declared first, because collections can hold each other in any combination
template <class T> std::string str(const List<T>& list);
template <class K, class V> std::string str(const Dict<K, V>& dict);
template <class... T> std::string str(const std::tuple<T...>& tuple);

template <class T>
std::string item_text(const T& value) {
    if constexpr (std::is_same_v<T, std::string>) return quoted(value);
    else return str(value);
}

template <class T>
std::string str(const List<T>& list) {
    std::string result = "[";
    for (const auto& item : *list.items) {
        if (result.size() > 1) result += ", ";
        result += item_text(static_cast<const T&>(item));
    }
    return result + "]";
}

template <class K, class V>
std::string str(const Dict<K, V>& dict) {
    std::string result = "{";
    for (const auto& [key, value] : dict.data->entries) {
        if (result.size() > 1) result += ", ";
        result += item_text(key) + ": " + item_text(value);
    }
    return result + "}";
}

template <class... T>
std::string str(const std::tuple<T...>& tuple) {
    std::string result = "(";
    std::apply([&](const T&... item) { ((result += (result.size() > 1 ? ", " : "") + item_text(item)), ...); }, tuple);
    return result + (sizeof...(T) == 1 ? ",)" : ")");
}

// --------------------------------------------------- reading and changing

template <class T> std::int64_t length(const List<T>& list) { return list.size(); }
template <class K, class V> std::int64_t length(const Dict<K, V>& dict) { return dict.size(); }
template <class... T> std::int64_t length(const std::tuple<T...>&) { return sizeof...(T); }

// Turns an index into a position; negative ones count from the end
inline std::size_t position(int line, std::int64_t index, std::int64_t size, const char* kind, const char* unit) {
    const std::int64_t result = index < 0 ? index + size : index;
    if (result < 0 || result >= size)
        fail(line, "there is no [" + str(index) + "] in a " + kind + " of " + str(size) + " " + unit + (size == 1 ? "" : "s"));
    return static_cast<std::size_t>(result);
}

template <class T>
T get(int line, const List<T>& list, std::int64_t index) {
    return static_cast<T>((*list.items)[position(line, index, list.size(), "list", "item")]);
}

inline std::string get(int line, const std::string& text, std::int64_t index) {
    const auto all = characters(text);
    return all[position(line, index, static_cast<std::int64_t>(all.size()), "text", "character")];
}

template <class K, class V>
V get(int line, const Dict<K, V>& dict, const K& key) {
    const auto found = dict.data->positions.find(key);
    if (found == dict.data->positions.end()) fail(line, "this dict has no key " + item_text(key));
    return dict.data->entries[found->second].second;
}

template <class T>
void set(int line, const List<T>& list, std::int64_t index, const T& value) {
    (*list.items)[position(line, index, list.size(), "list", "item")] = value;
}

template <class K, class V>
void set(int, const Dict<K, V>& dict, const K& key, const V& value) { dict.put(key, value); }

template <class T>
void append(const List<T>& list, const T& value) {
    const T copy = value;  // it may be an item of this list
    list.items->push_back(copy);
}

template <class T>
T pop(int line, const List<T>& list, std::int64_t index = -1) {
    if (list.size() == 0) fail(line, "cannot pop from an empty list");
    const auto place = list.items->begin() + position(line, index, list.size(), "list", "item");
    const T result = static_cast<T>(*place);
    list.items->erase(place);
    return result;
}

template <class K, class V>
List<K> keys(const Dict<K, V>& dict) {
    List<K> result;
    for (const auto& entry : dict.data->entries) result.items->push_back(entry.first);
    return result;
}

template <class K, class V>
List<V> values(const Dict<K, V>& dict) {
    List<V> result;
    for (const auto& entry : dict.data->entries) result.items->push_back(entry.second);
    return result;
}

// xs += ys changes the shared list
template <class T>
void extend(const List<T>& list, const List<T>& more) {
    const auto added = *more.items;  // a copy, for xs += xs
    list.items->insert(list.items->end(), added.begin(), added.end());
}

// xs *= n changes the shared list too
template <class T>
void replace(const List<T>& list, const List<T>& content) { *list.items = *content.items; }

template <class T>
List<T> concat(const List<T>& a, const List<T>& b) {
    List<T> result;
    *result.items = *a.items;
    extend(result, b);
    return result;
}

template <class T>
List<T> repeat(int line, const List<T>& list, std::int64_t count) {
    List<T> result;
    if (count <= 0 || list.size() == 0) return result;
    if (static_cast<std::uint64_t>(count) > result.items->max_size() / list.items->size()) fail(line, "this list is too long");
    result.items->reserve(list.items->size() * static_cast<std::size_t>(count));
    for (std::int64_t i = 0; i < count; ++i) result.items->insert(result.items->end(), list.items->begin(), list.items->end());
    return result;
}

using Bound = std::optional<std::int64_t>;

// The positions of [start:stop:step], with Python's rules for missing, negative and large bounds
inline Range slice_positions(int line, std::int64_t size, Bound start, Bound stop, Bound step_bound) {
    const std::int64_t step = step_bound.value_or(1);
    if (step == 0) fail(line, "the step of a slice cannot be 0");
    const std::int64_t low = step > 0 ? 0 : -1, high = step > 0 ? size : size - 1;
    const auto clamp = [&](std::int64_t bound) {
        if (bound < 0) bound += size;
        return bound < low ? low : bound > high ? high : bound;
    };
    const std::int64_t first = start ? clamp(*start) : (step > 0 ? low : high);
    const std::int64_t last = stop ? clamp(*stop) : (step > 0 ? high : low);
    return Range(line, first, last, step);
}

template <class T>
List<T> slice(int line, const List<T>& list, Bound start, Bound stop, Bound step) {
    List<T> result;
    for (auto i : slice_positions(line, list.size(), start, stop, step)) result.items->push_back((*list.items)[i]);
    return result;
}

inline std::string slice(int line, const std::string& text, Bound start, Bound stop, Bound step) {
    const auto all = characters(text);
    std::string result;
    for (auto i : slice_positions(line, static_cast<std::int64_t>(all.size()), start, stop, step)) result += all[i];
    return result;
}

// Loops over a list see items added on the way, as in Python
template <class T>
struct ListLoop {
    List<T> list;
    struct Iterator {
        const List<T>* list;
        std::size_t index;
        T operator*() const { return static_cast<T>((*list->items)[index]); }
        void operator++() { ++index; }
        bool operator!=(const Iterator&) const { return index < list->items->size(); }
    };
    Iterator begin() const { return {&list, 0}; }
    Iterator end() const { return {&list, 0}; }
};

template <class K, class V>
struct DictLoop {
    int line;
    Dict<K, V> dict;
    std::int64_t size;
    struct Iterator {
        const DictLoop* loop;
        std::int64_t index;
        K operator*() const { return loop->dict.data->entries[index].first; }
        void operator++() { ++index; }
        bool operator!=(const Iterator&) const {
            if (loop->dict.size() != loop->size) fail(loop->line, "keys were added to this dict while looping over it");
            return index < loop->size;
        }
    };
    Iterator begin() const { return {this, 0}; }
    Iterator end() const { return {this, 0}; }
};

template <class T> ListLoop<T> each(int, const List<T>& list) { return {list}; }
template <class K, class V> DictLoop<K, V> each(int line, const Dict<K, V>& dict) { return {line, dict, dict.size()}; }
inline std::vector<std::string> each(int, const std::string& text) { return characters(text); }

// A function stored in a variable, checked before it is called
template <class R, class... A>
const std::function<R(A...)>& callable(int line, const std::function<R(A...)>& function) {
    if (!function) fail(line, "this function variable has no value yet");
    return function;
}

// ----------------------------------------------------------- input and output

inline bool on_screen = false;

inline void print(std::initializer_list<std::string> parts) {
    std::string text;
    for (const auto& part : parts) {
        if (&part != parts.begin()) text += ' ';
        text += part;
    }
    text += '\n';
    std::fwrite(text.data(), 1, text.size(), stdout);
    if (on_screen) std::fflush(stdout);
}

// Reads one line without its line ending; returns false when there is no more input
inline bool read_line(std::string& result) {
    result.clear();
#ifdef _WIN32
    // The console gives reliable non-English text only through its UTF-16 functions
    const HANDLE console = GetStdHandle(STD_INPUT_HANDLE);
    DWORD mode;
    if (GetConsoleMode(console, &mode)) {
        std::wstring wide;
        wchar_t unit;
        DWORD count;
        while (ReadConsoleW(console, &unit, 1, &count, nullptr) && count == 1) {
            if (unit == 26 && wide.empty()) return false;  // Ctrl+Z
            if (unit == L'\n') break;
            if (unit != L'\r') wide += unit;
        }
        if (wide.empty()) return count == 1;
        const int length = static_cast<int>(wide.size());
        result.resize(WideCharToMultiByte(CP_UTF8, 0, wide.data(), length, nullptr, 0, nullptr, nullptr));
        WideCharToMultiByte(CP_UTF8, 0, wide.data(), length, result.data(), static_cast<int>(result.size()), nullptr, nullptr);
        return true;
    }
#endif
    int byte;
    while ((byte = std::getchar()) != EOF && byte != '\n') result += static_cast<char>(byte);
    if (byte == EOF && result.empty()) return false;
    if (!result.empty() && result.back() == '\r') result.pop_back();
    return true;
}

inline std::string input(int line, const std::string& prompt = "") {
    std::fwrite(prompt.data(), 1, prompt.size(), stdout);
    std::fflush(stdout);
    std::string text;
    if (!read_line(text)) fail(line, "there is no more input to read");
    return text;
}

// Runs the program; the result is the exit code
inline int run(void (*program)()) {
#ifdef _WIN32
    _setmode(_fileno(stdout), _O_BINARY);
    _setmode(_fileno(stderr), _O_BINARY);
    on_screen = _isatty(_fileno(stdout));
    const UINT old_code_page = GetConsoleOutputCP();
    SetConsoleOutputCP(CP_UTF8);
#else
    on_screen = isatty(STDOUT_FILENO);
#endif
    std::setvbuf(stdout, nullptr, _IOFBF, 1 << 16);

    int exit_code = 1;
    std::string problem;
    try {
        program();
        exit_code = 0;
    } catch (const RuntimeError& error) {
        problem = "Line " + std::to_string(error.line) + ": " + error.message;
    } catch (const std::bad_alloc&) {
        problem = "out of memory";
    }
    std::fflush(stdout);
    if (exit_code != 0) std::fprintf(stderr, "[Runtime Error] %s\n", problem.c_str());
#ifdef _WIN32
    if (old_code_page != 0) SetConsoleOutputCP(old_code_page);
#endif
    return exit_code;
}

}  // namespace cmm
