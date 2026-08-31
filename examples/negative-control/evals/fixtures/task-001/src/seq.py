def last_n(items, n):
    # BUG: off by one — drops one element.
    return items[len(items) - n + 1:]
