"""Round-3 corpus, kept separate from the immutable prior legacy fixtures."""
CASES = {
    'list_empty_spread': 'def f():\n    return [*()]\n',
    'tuple_empty_spread': 'def f():\n    return (*(),)\n',
    'set_empty_spread': 'def f():\n    return {*()}\n',
    'list_tuple_spread': 'def f():\n    return [*(1, 2)]\n',
    'tuple_tuple_spread': 'def f():\n    return (*(1, 2),)\n',
    'set_tuple_spread': 'def f():\n    return {*(1, 2)}\n',
    'call_tuple_spread': 'def collect(*args):\n    return args\ndef f():\n    return collect(*(1, 2))\n',
    'call_list_spread': 'def collect(*args):\n    return args\ndef f():\n    return collect(*[1, 2])\n',
    'call_empty_spread': 'def collect(*args):\n    return args\ndef f():\n    return collect(*())\n',
}
