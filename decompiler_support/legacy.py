"""Shared Python 3.5--3.8 source reconstruction using the portable reader.

Only the old call/function/block protocols live here. Expressions, condition
graphs, closures and AST emission reuse the existing 3.9 reconstruction engine.
No matching interpreter, native marshal, or native disassembly is used.
"""
import ast
from bisect import bisect_left
from dataclasses import replace

from pyc_to_bytecode import CodeInfo, PycError, load_pyc, parse_pyc, instructions, version_from_magic
from py39Decompiler.decompiler import Decompiler as _BaseDecompiler
from py39Decompiler.decompiler import INPLACE_OPS, _merge_dicts
from py39Decompiler.disassembler import Instruction
from .registry import LEGACY_SOURCE_VERSIONS

VERSIONS = LEGACY_SOURCE_VERSIONS
_SETUPS = frozenset(('SETUP_LOOP', 'SETUP_EXCEPT', 'SETUP_FINALLY', 'SETUP_WITH', 'SETUP_ASYNC_WITH'))
_JUMPS = _SETUPS | frozenset(('JUMP_ABSOLUTE', 'JUMP_FORWARD', 'FOR_ITER', 'CONTINUE_LOOP',
                            'POP_JUMP_IF_FALSE', 'POP_JUMP_IF_TRUE', 'JUMP_IF_FALSE_OR_POP',
                            'JUMP_IF_TRUE_OR_POP', 'JUMP_IF_NOT_EXC_MATCH', 'CALL_FINALLY'))
_PROTOCOL = frozenset(('POP_BLOCK', 'POP_EXCEPT', 'END_FINALLY', 'BEGIN_FINALLY',
                       'CALL_FINALLY', 'POP_FINALLY', 'WITH_CLEANUP_FINISH'))


class PyCParser:
    """Compatibility API; the sole marshal/header implementation is portable."""
    get_python_version = staticmethod(version_from_magic)

    @staticmethod
    def parse(data):
        parsed = parse_pyc(data)
        if parsed.python_version not in VERSIONS:
            raise PycError('legacy back end does not support Python ' + parsed.python_version)
        return parsed

    @staticmethod
    def parse_file(path):
        parsed = load_pyc(path)
        if parsed.python_version not in VERSIONS:
            raise PycError('legacy back end does not support Python ' + parsed.python_version)
        return parsed


class LegacyDisassembler:
    def disassemble(self, code, show_lineno=True):
        raw = [ins for ins in instructions(code) if ins.opname != 'EXTENDED_ARG']
        out, previous_line = [], None
        for index, ins in enumerate(raw):
            name = ins.opname
            if (name == 'COMPARE_OP' and ins.argval == 'exception match'
                    and index + 1 < len(raw) and raw[index + 1].opname == 'POP_JUMP_IF_FALSE'):
                continue
            if (name == 'POP_JUMP_IF_FALSE' and index > 0
                    and raw[index - 1].opname == 'COMPARE_OP' and raw[index - 1].argval == 'exception match'):
                name = 'JUMP_IF_NOT_EXC_MATCH'
            if (name == 'SETUP_EXCEPT' and index + 1 < len(raw)
                    and raw[index + 1].opname == 'GET_ANEXT'):
                name = 'SETUP_FINALLY'  # common comprehension head spelling
            if (name in ('LOAD_GLOBAL', 'LOAD_NAME') and ins.argval == 'AssertionError'
                    and index > 0 and raw[index - 1].opname == 'POP_JUMP_IF_TRUE'):
                name = 'LOAD_ASSERTION_ERROR'
            # MAP_ADD evaluated value BEFORE key until 3.8. The common engine
            # consumes key/value, including its comprehension-only fast path.
            if name == 'MAP_ADD' and code.version < (3, 8):
                rotate = Instruction(ins.offset, 2, 'ROT_TWO', None, None, '')
                rotate.raw_offset = ins.offset
                out.append(rotate)
            line = ins.line if ins.line != previous_line and show_lineno else None
            previous_line = ins.line
            item = Instruction(ins.offset, ins.opcode, name, ins.arg, ins.argval, ins.argrepr,
                               line_no=line, is_jump_target=ins.is_jump_target)
            item.raw_offset, item.raw_opname, item.source_line = ins.offset, ins.opname, ins.line
            out.append(item)
        # The common AST engine uses a two-byte view. This is also needed for
        # 3.5's variable-width bytecode. Never change the actual co_code bytes.
        addresses = {}
        for index, ins in enumerate(out):
            addresses.setdefault(ins.offset, index * 2)
        known = sorted(addresses)

        def target(offset):
            at = bisect_left(known, offset)
            return addresses[known[at]] if at < len(known) else len(out) * 2

        for index, ins in enumerate(out):
            if ins.opname in _JUMPS and isinstance(ins.argval, int):
                ins.argval = target(ins.argval)
            ins.offset = index * 2
        # Old blocks have one lexical POP_BLOCK, even when that close is dead
        # after a return. 3.8's multiple unwind pops are resolved by the back end.
        if code.version < (3, 8):
            blocks = []
            for ins in out:
                if ins.opname in _SETUPS:
                    blocks.append(ins)
                elif ins.opname == 'POP_BLOCK' and blocks:
                    blocks.pop().block_pop = ins.offset
        return out


class _PendingClass(ast.expr):
    """A class value awaiting its decorator calls and final binding."""
    _fields = ()

    def __init__(self, definition):
        self.definition = definition


class LegacyDecompiler(_BaseDecompiler):
    _COND_EXPR_OPS = _BaseDecompiler._COND_EXPR_OPS | {
        'BUILD_LIST_UNPACK', 'BUILD_TUPLE_UNPACK', 'BUILD_TUPLE_UNPACK_WITH_CALL',
        'BUILD_SET_UNPACK', 'BUILD_MAP_UNPACK', 'BUILD_MAP_UNPACK_WITH_CALL',
        'CALL_FUNCTION_VAR', 'CALL_FUNCTION_VAR_KW',
    }
    _IFEXP_EXPR_OPS = _BaseDecompiler._IFEXP_EXPR_OPS | _COND_EXPR_OPS
    _IFEXP_CONT_OPS = _BaseDecompiler._IFEXP_CONT_OPS | {
        'GET_ITER', 'JUMP_IF_FALSE_OR_POP', 'JUMP_IF_TRUE_OR_POP',
    }
    _ITERABLE_JUMPS = _BaseDecompiler._VALUE_GUARD_OPS | {'JUMP_FORWARD', 'JUMP_ABSOLUTE'}

    def __init__(self, version):
        if version not in VERSIONS:
            raise ValueError('unsupported legacy version ' + str(version))
        super().__init__()
        self.version = tuple(map(int, version.split('.')))
        self.dis = LegacyDisassembler()

    def decompile(self, code):
        if not isinstance(code, CodeInfo) or code.version != self.version:
            raise TypeError('load a Python %d.%d .pyc with pyc_to_bytecode.load_pyc first' % self.version)
        return super().decompile(code)

    def _insert_dead_block_closes(self, instructions):
        return instructions  # These compilers retained their unreachable closes.

    def _find_pop_block(self, instructions, setup_idx, target_offset):
        if hasattr(instructions[setup_idx], 'block_pop'):
            return self._find_target_idx(instructions, instructions[setup_idx].block_pop)
        if self.version == (3, 8):
            entry = self._find_target_idx(instructions, target_offset)
            nested = []
            for index in range(setup_idx + 1, entry):
                if instructions[index].opname in _SETUPS - {'SETUP_LOOP'}:
                    end = self._legacy_end(instructions, index)
                    if end < entry:
                        nested.append((index, end + 1))
            candidates = [index for index in range(setup_idx + 1, entry)
                          if instructions[index].opname == 'POP_BLOCK'
                          and not any(start < index < end for start, end in nested)]
            if candidates:
                # Unlike 3.10+, 3.8 retained the DEAD normal close behind an
                # early return/continue/break. The CFG only sees the early pop.
                return candidates[-1]
        return super()._find_pop_block(instructions, setup_idx, target_offset)

    def _find_while_cond(self, instructions, start, end):
        if self.version < (3, 8):
            return None  # SETUP_LOOP explicitly bounds both the loop and its else.
        return super()._find_while_cond(instructions, start, end)

    def _find_while_true_back_edge(self, instructions, start, end):
        if self.version < (3, 8):
            return None
        return super()._find_while_true_back_edge(instructions, start, end)

    def _emit_while_cond(self, code, instructions, start, end, cond_jump, back_edge, loop_end, stmts):
        if self.version == (3, 8):
            from py39Decompiler.condition_graph import read_condition
            parsed = read_condition(self, code, instructions, start, min(end, back_edge))
            if (parsed is not None and parsed['failure'] == instructions[cond_jump].argval
                    and parsed['body'] <= back_edge):
                head = instructions[start].offset
                exit_offset = (instructions[loop_end].offset if loop_end < len(instructions)
                               else instructions[-1].offset + 2)
                body = self._emit_loop_body(code, instructions, parsed['body'], back_edge, head, exit_offset)
                orelse = self._emit_while_else(code, instructions, cond_jump, exit_offset)
                stmts.append(ast.While(test=parsed['test'], body=body, orelse=orelse))
                return
        return super()._emit_while_cond(code, instructions, start, end, cond_jump, back_edge, loop_end, stmts)

    def _tail_is_jump_reached(self, instructions, tail_idx):
        if tail_idx >= len(instructions):
            return False
        target = instructions[tail_idx].offset
        return any(ins.opname in ('JUMP_FORWARD', 'JUMP_ABSOLUTE') and ins.argval == target
                   and not any(start <= index < end for start, end in self._handled_ranges)
                   for index, ins in enumerate(instructions[:tail_idx]))

    def _process_instruction(self, instr, instructions, idx, code, stack, stmts,
                             is_module=False, limit=None):
        name = instr.opname
        if name == 'SETUP_LOOP':
            return self._legacy_loop(instructions, idx, code, stack, stmts)
        if name in ('SETUP_FINALLY', 'SETUP_EXCEPT'):
            if idx + 1 < len(instructions) and instructions[idx + 1].opname == 'GET_ANEXT':
                return 1  # async-iterator protocol; not a source-level try.
            return self._legacy_try(instructions, idx, code, stack, stmts)
        if name in ('SETUP_WITH', 'SETUP_ASYNC_WITH'):
            return self._legacy_with(instructions, idx, code, stack, stmts)
        if name == 'BREAK_LOOP':
            stmts.append(ast.Break())
            return 1
        if name == 'CONTINUE_LOOP':
            stmts.append(ast.Continue())
            return 1
        if name in _PROTOCOL:
            return 1
        if (name == 'POP_TOP' and idx > 1 and instructions[idx - 1].opname == 'ROT_TWO'
                and (instructions[idx - 2].opname == 'POP_BLOCK'
                     or idx + 1 < len(instructions) and instructions[idx + 1].opname == 'CALL_FINALLY')):
            return 1  # 3.8 drops the hidden finally sentinel, not the return value.
        if name == 'WITH_CLEANUP_START':
            end = idx + 1
            if end < len(instructions) and instructions[end].opname == 'GET_AWAITABLE':
                end += 1
                if end < len(instructions) and instructions[end].opname == 'LOAD_CONST':
                    end += 1
                if end < len(instructions) and instructions[end].opname == 'YIELD_FROM':
                    end += 1
            return end - idx
        if (name == 'GET_AITER' and self.version < (3, 7) and idx + 2 < len(instructions)
                and instructions[idx + 1].opname == 'LOAD_CONST'
                and instructions[idx + 2].opname == 'YIELD_FROM'):
            return 3  # old __aiter__ await: retain the iterable for a comp call.
        if name == 'BUILD_TUPLE' and not instr.arg:
            stack.append(ast.Tuple(elts=[], ctx=ast.Load()))
            return 1
        if name == 'YIELD_VALUE' and stack:
            # The outgoing value is replaced by the value sent on resumption.
            # Only the next consumer (POP_TOP, a store, a call, ...) determines
            # whether the yield belongs to a statement or a larger expression.
            stack.append(ast.Yield(value=stack.pop()))
            return 1
        if name in ('UNPACK_SEQUENCE', 'UNPACK_EX') and stack:
            target, after = self._parse_store_target(instructions, idx, limit)
            if target is not None:
                stmts.append(ast.Assign(targets=[target], value=stack.pop()))
                return after - idx
        if name == 'IMPORT_NAME':
            consumed = self._absolute_import(instructions, idx, stack, stmts, limit)
            if consumed:
                return consumed
        if name in self._STORE_OPS and stack and isinstance(stack[-1], _PendingClass):
            stmts.append(stack.pop().definition)
            return 1
        if name in ('DELETE_GLOBAL', 'DELETE_DEREF'):
            # The common scope pass already inspects these instructions to
            # distinguish globals, free variables and locally bound cells.
            stmts.append(ast.Delete(targets=[ast.Name(id=instr.argval, ctx=ast.Del())]))
            return 1
        if name.startswith('BUILD_') and 'UNPACK' in name:
            return self._legacy_unpack(instr, stack)
        if name == 'STORE_ANNOTATION' and stack:
            target = ast.Subscript(value=ast.Name(id='__annotations__', ctx=ast.Load()),
                                   slice=ast.Constant(value=instr.argval), ctx=ast.Store())
            stmts.append(ast.Assign(targets=[target], value=stack.pop()))
            return 1
        if name in INPLACE_OPS:
            consumed = self._inplace_store(instructions, idx, stack, stmts, limit)
            if consumed:
                return consumed
        return super()._process_instruction(instr, instructions, idx, code, stack, stmts,
                                            is_module=is_module, limit=limit)

    def _parse_store_target(self, instructions, index, limit=None):
        """Treat nested unpacking as one target, including the starred slot."""
        end = len(instructions) if limit is None else limit
        if index >= end:
            return None, index
        ins = instructions[index]
        if ins.opname not in ('UNPACK_SEQUENCE', 'UNPACK_EX'):
            target, after = super()._parse_store_target(instructions, index)
            return (target, after) if after <= end else (None, index)
        count, star = ins.arg, None
        if ins.opname == 'UNPACK_EX':
            star = count & 0xff
            count = star + 1 + (count >> 8)
        if count > end - index - 1:
            return None, index
        elements, after = [], index + 1
        for slot in range(count):
            target, after = self._parse_store_target(instructions, after, end)
            if target is None:
                return None, index
            elements.append(ast.Starred(value=target, ctx=ast.Store()) if slot == star else target)
        # UNPACK_SEQUENCE 1 still requires a one-element tuple target.
        return ast.Tuple(elts=elements, ctx=ast.Store()), after

    def _absolute_import(self, instructions, idx, stack, stmts, limit):
        """Read the import and its binding together, not as an assignment."""
        if len(stack) < 2:
            return 0
        level, fromlist = stack[-2:]
        if not (isinstance(level, ast.Constant) and level.value == 0
                and isinstance(fromlist, ast.Constant) and fromlist.value is None):
            return 0  # Leave `from ... import ...` to the common reader.
        end = len(instructions) if limit is None else limit
        module = instructions[idx].argval
        root, *parts = module.split('.')
        cursor = idx + 1
        if cursor >= end:
            return 0
        dotted_alias = bool(parts) and instructions[cursor].opname not in self._STORE_OPS
        if dotted_alias:
            member = 'LOAD_ATTR' if self.version < (3, 7) else 'IMPORT_FROM'
            for index, part in enumerate(parts):
                if (cursor >= end or instructions[cursor].opname != member
                        or instructions[cursor].argval != part):
                    return 0
                cursor += 1
                if member == 'IMPORT_FROM' and index + 1 < len(parts):
                    if [op.opname for op in instructions[cursor:min(cursor + 2, end)]] != ['ROT_TWO', 'POP_TOP']:
                        return 0
                    cursor += 2
        if cursor >= end or instructions[cursor].opname not in self._STORE_OPS:
            return 0
        binding = instructions[cursor].argval
        cursor += 1
        if dotted_alias and self.version >= (3, 7):
            if cursor >= end or instructions[cursor].opname != 'POP_TOP':
                return 0
            cursor += 1
        del stack[-2:]
        # A repeated import is observable (e.g. an import hook) and can bind a
        # different name on each call, even for the same module.
        alias = binding if dotted_alias or binding != root else None
        stmts.append(ast.Import(names=[ast.alias(name=module, asname=alias)]))
        return cursor - idx

    def _inplace_store(self, instructions, idx, stack, stmts, limit):
        """Consume the saved receiver/key along with an augmented store."""
        end = len(instructions) if limit is None else limit
        if idx + 2 >= end or len(stack) < 3:
            return 0
        rotate, store = instructions[idx + 1:idx + 3]
        if rotate.is_jump_target or store.is_jump_target:
            return 0
        target, value = stack[-2:]
        if (isinstance(target, ast.Attribute) and rotate.opname == 'ROT_TWO'
                and store.opname == 'STORE_ATTR' and store.argval == target.attr
                and stack[-3] is target.value):
            width = 3
        elif (isinstance(target, ast.Subscript) and rotate.opname == 'ROT_THREE'
                and store.opname == 'STORE_SUBSCR' and len(stack) >= 4
                and stack[-4] is target.value):
            # BINARY_SUBSCR can normalize a constant tuple key into an AST
            # tuple, so the receiver identity and write-back shape anchor it.
            width = 4
        else:
            return 0
        del stack[-width:]
        stmts.append(ast.AugAssign(target=self._to_store_ctx(target),
                                  op=INPLACE_OPS[instructions[idx].opname](), value=value))
        return 3

    def _legacy_unpack(self, instr, stack):
        count = instr.arg or 0
        if self.version == (3, 5) and instr.opname == 'BUILD_MAP_UNPACK_WITH_CALL':
            count &= 0xff
        if count > len(stack):
            raise PycError('not enough unpack operands')
        groups = stack[-count:] if count else []
        if count:
            del stack[-count:]
        if instr.opname.startswith('BUILD_MAP'):
            if count == 1:
                # A single map-unpack operand is unambiguously **mapping.
                # Flattening a literal loses both nesting and the unpack opcode.
                result = ast.Dict(keys=[None], values=groups)
            elif groups and all(isinstance(group, ast.Dict) for group in groups):
                first = groups[0]
                if first.keys and all(key is not None for key in first.keys):
                    result = ast.Dict(keys=list(first.keys), values=list(first.values))
                else:
                    result = ast.Dict(keys=[None], values=[first])
                # Keep each subsequent literal as a separate mapping operand.
                # In calls this also preserves duplicate-key validation, rather
                # than producing illegal repeated named keyword arguments.
                result.keys.extend(None for _ in groups[1:])
                result.values.extend(groups[1:])
            else:
                result = ast.Dict(keys=[], values=[])
                for group in groups:
                    result = _merge_dicts(result, group)
        else:
            elements = []
            for group in groups:
                # One input to an UNPACK opcode cannot be an ordinary literal
                # display: the compiler emitted this opcode specifically for
                # its star. Flattening even () removes the protocol, and turns
                # an empty ast.Set into the invalid {} (a dict) source form.
                if count == 1:
                    elements.append(ast.Starred(value=group, ctx=ast.Load()))
                elif isinstance(group, ast.Tuple):
                    elements.extend(group.elts)
                elif isinstance(group, ast.Constant) and isinstance(group.value, tuple):
                    elements.extend(ast.Constant(value=value) for value in group.value)
                else:
                    elements.append(ast.Starred(value=group, ctx=ast.Load()))
            result = (ast.List(elts=elements, ctx=ast.Load()) if instr.opname.startswith('BUILD_LIST') else
                      ast.Set(elts=elements) if instr.opname.startswith('BUILD_SET') else
                      ast.Tuple(elts=elements, ctx=ast.Load()))
        stack.append(result)
        return 1

    def _process_call(self, opname, instr, stack, stmts):
        if (opname == 'CALL_FUNCTION' and instr.arg == 1 and len(stack) >= 2
                and isinstance(stack[-1], _PendingClass)):
            pending = stack.pop()
            pending.definition.decorator_list.insert(0, stack.pop())
            stack.append(pending)
            return 1
        before = len(stmts)
        consumed = self._legacy_call(opname, instr, stack, stmts)
        if len(stmts) > before and isinstance(stmts[-1], ast.ClassDef):
            # The common reader emits __build_class__ immediately. Keep it on
            # the stack here: a class decorator receives that very value and
            # can replace it before the compiler stores the binding.
            stack.append(_PendingClass(stmts.pop()))
        return consumed

    def _legacy_call(self, opname, instr, stack, stmts):
        if opname == 'CALL_FUNCTION_EX':
            position = -2 if (instr.arg or 0) & 1 else -1
            if (instr.arg or 0) & 1 and len(stack) >= 3:
                arguments, keywords = stack[-2], stack[-1]
                empty_arguments = (isinstance(arguments, ast.Tuple) and not arguments.elts
                                   or isinstance(arguments, ast.Constant) and arguments.value == ())
                if empty_arguments and isinstance(keywords, ast.Dict) and all(key is not None for key in keywords.keys):
                    # With no positional operands, EX proves **kwargs even if
                    # the mapping is empty or contains only literal string keys.
                    stack[-1] = ast.Dict(keys=[None], values=[keywords])
            if len(stack) >= -position and not (instr.arg or 0) & 1:
                operand = stack[position]
                if (isinstance(operand, (ast.Tuple, ast.List))
                        and not any(isinstance(item, ast.Starred) for item in operand.elts)
                        or isinstance(operand, ast.Constant) and isinstance(operand.value, tuple)):
                    # EX without a kwargs mapping proves an explicit * operand.
                    # Keep the whole literal so recompilation still emits EX.
                    stack[position] = ast.Tuple(elts=[ast.Starred(value=operand, ctx=ast.Load())], ctx=ast.Load())
            elif len(stack) >= -position and isinstance(stack[position], ast.Constant) \
                    and isinstance(stack[position].value, tuple):
                stack[position] = ast.Tuple(elts=[ast.Constant(value=value) for value in stack[position].value], ctx=ast.Load())
        if self.version != (3, 5) or opname not in (
                'CALL_FUNCTION', 'CALL_FUNCTION_VAR', 'CALL_FUNCTION_KW', 'CALL_FUNCTION_VAR_KW'):
            return super()._process_call(opname, instr, stack, stmts)
        positional, keywords = (instr.arg or 0) & 255, ((instr.arg or 0) >> 8) & 255
        has_star = opname in ('CALL_FUNCTION_VAR', 'CALL_FUNCTION_VAR_KW')
        has_mapping = opname in ('CALL_FUNCTION_KW', 'CALL_FUNCTION_VAR_KW')
        if not keywords and not has_star and not has_mapping:
            return super()._process_call('CALL_FUNCTION', replace(instr, arg=positional), stack, stmts)
        mapping = stack.pop() if has_mapping else None
        pairs = []
        for _ in range(keywords):
            v, k = stack.pop(), stack.pop()
            pairs.insert(0, (k, v))
        star = stack.pop() if has_star else None
        arguments = [stack.pop() for _ in range(positional)][::-1]
        if has_star:
            arguments.append(ast.Starred(value=star, ctx=ast.Load()))
        if has_mapping:
            pairs.append((None, mapping))
        if not has_star and not has_mapping:
            stack.extend(arguments + [v for _, v in pairs])
            stack.append(ast.Tuple(elts=[k for k, _ in pairs], ctx=ast.Load()))
            return super()._process_call('CALL_FUNCTION_KW', replace(instr, arg=positional + keywords), stack, stmts)
        stack.append(ast.Tuple(elts=arguments, ctx=ast.Load()))
        if pairs:
            stack.append(ast.Dict(keys=[k for k, _ in pairs], values=[v for _, v in pairs]))
        return super()._process_call('CALL_FUNCTION_EX', replace(instr, arg=int(bool(pairs))), stack, stmts)

    def _process_make_function(self, instr, stack, stmts, code):
        if self.version != (3, 5):
            return super()._process_make_function(instr, stack, stmts, code)
        packed = instr.arg or 0
        positional, keyword, annotated = packed & 255, (packed >> 8) & 255, packed >> 16
        name, function = stack.pop(), stack.pop()
        annotations = None
        if annotated:
            names = stack.pop()
            keys = list(names.value) if isinstance(names, ast.Constant) else [item.value for item in names.elts]
            values = [stack.pop() for _ in range(annotated - 1)][::-1]
            annotations = ast.Dict(keys=[ast.Constant(value=key) for key in keys], values=values)
        pairs = []
        for _ in range(keyword):
            v, k = stack.pop(), stack.pop()
            pairs.insert(0, (k, v))
        defaults = [stack.pop() for _ in range(positional)][::-1]
        flags = 8 if instr.opname == 'MAKE_CLOSURE' else 0
        if defaults:
            flags |= 1
            stack.append(ast.Tuple(elts=defaults, ctx=ast.Load()))
        if pairs:
            flags |= 2
            stack.append(ast.Dict(keys=[k for k, _ in pairs], values=[v for _, v in pairs]))
        if annotations is not None:
            flags |= 4
            stack.append(annotations)
        stack.extend((function, name))
        return super()._process_make_function(replace(instr, opname='MAKE_FUNCTION', arg=flags), stack, stmts, code)

    def _strip_class_artifacts(self, body):
        return super()._strip_class_artifacts(self._merge_annassigns(body))

    def _statements_to_source(self, stmts, indent_level, code=None, is_module=False):
        # New HOST AST schemas must not change the TARGET bytecode protocol.
        for node in ast.walk(ast.Module(body=stmts, type_ignores=[])):
            if 'type_params' in node._fields and not hasattr(node, 'type_params'):
                node.type_params = []
        return super()._statements_to_source(stmts, indent_level, code, is_module=is_module)

    def _open_comprehension_clause(self, instrs, idx, generators, heads, pending_iter, stack, is_async=False):
        following = super()._open_comprehension_clause(instrs, idx, generators, heads, pending_iter, stack,
                                                       is_async=is_async)
        if is_async and following is not None:
            if following < len(instrs) and instrs[following].opname == 'POP_BLOCK':
                following += 1
            if following < len(instrs) and instrs[following].opname == 'JUMP_FORWARD':
                following = self._find_target_idx(instrs, instrs[following].argval)
        return following

    def _process_yield_from(self, instr, instructions, idx, code, stack, stmts, limit=None, node=ast.YieldFrom):
        # Async list/set/dict comprehensions are implicitly awaited by the
        # compiler. Printing another "await" would await their final container.
        if node is ast.Await and stack and isinstance(stack[-1], (ast.ListComp, ast.SetComp, ast.DictComp)):
            comp = stack[-1]
            if any(gen.is_async for gen in comp.generators) or any(isinstance(item, ast.Await) for item in ast.walk(comp)):
                end = idx + 1
                if end < len(instructions) and instructions[end].opname == 'LOAD_CONST':
                    end += 1
                if end < len(instructions) and instructions[end].opname == 'YIELD_FROM':
                    end += 1
                    if end < len(instructions) and instructions[end].opname == 'POP_TOP':
                        stmts.append(ast.Expr(value=stack.pop()))
                        end += 1
                    return end - idx
        return super()._process_yield_from(instr, instructions, idx, code, stack, stmts, limit=limit, node=node)

    def _legacy_end(self, instructions, setup, memo=None):
        memo = {} if memo is None else memo
        if setup in memo:
            return memo[setup]
        entry = self._find_target_idx(instructions, instructions[setup].argval)
        memo[setup] = len(instructions)
        if (setup + 1 < len(instructions) and instructions[setup + 1].opname == 'GET_ANEXT'
                and entry < len(instructions) and instructions[entry].opname == 'END_ASYNC_FOR'):
            memo[setup] = entry
            return entry
        index = entry
        while index < len(instructions):
            ins = instructions[index]
            if ins.opname == 'END_FINALLY':
                memo[setup] = index
                return index
            if ins.opname in _SETUPS - {'SETUP_LOOP'} and index != setup:
                end = self._legacy_end(instructions, index, memo)
                if end < len(instructions):
                    index = end + 1
                    continue
            index += 1
        raise PycError('missing END_FINALLY for old block')

    def _legacy_loop(self, instructions, idx, code, stack, stmts):
        ins = instructions[idx]
        stop = self._find_target_idx(instructions, ins.argval)
        pop = self._find_pop_block(instructions, idx, ins.argval)
        head = idx + 1
        marker = head
        while marker < pop and instructions[marker].opname in self._COND_EXPR_OPS:
            marker += 1
        if marker < pop and instructions[marker].opname == 'GET_AITER':
            values = []
            self._emit_statements(code, instructions, start=head, end=marker, out_stack=values)
            self._legacy_async_for(instructions, marker, code, values, stmts, ins.argval)
            return max(1, stop - idx)
        values = []
        merge = self._iterable_merge(instructions, marker, pop)
        if merge is not None:
            # Include GET_ITER as the expression consumer, but leave FOR_ITER
            # for the existing loop reader. A real while guard jumps *past*
            # the iterable of a nested for, so it cannot qualify here.
            with self._isolated_state():
                prelude = self._emit_statements(code, instructions, start=head, end=merge + 1,
                                               out_stack=values)
            if not prelude and len(values) == 1:
                marker = merge
            else:
                values.clear()
        if not values:
            self._loop_heads.add(instructions[head].offset)
            try:
                self._emit_statements(code, instructions, start=head, end=marker, out_stack=values)
            finally:
                self._loop_heads.discard(instructions[head].offset)
        if marker < pop and instructions[marker].opname == 'GET_ITER':
            marker += 1
        if marker < pop and instructions[marker].opname == 'FOR_ITER':
            iterator = values[-1]
            head_offset = instructions[marker].offset
            natural = self._find_target_idx(instructions, instructions[marker].argval)
            target, body_start = self._parse_store_target(instructions, marker + 1)
            test = None
        else:
            target, iterator = None, None
            head_offset = instructions[head].offset
            natural = pop
            if (marker < pop and instructions[marker].opname in ('POP_JUMP_IF_FALSE', 'POP_JUMP_IF_TRUE')
                    and instructions[marker].argval == instructions[pop].offset):
                from py39Decompiler.condition_graph import read_condition
                parsed = read_condition(self, code, instructions, head, pop)
                if parsed is not None and parsed['failure'] == instructions[pop].offset:
                    # The entire decision graph belongs to the loop header.
                    # Reading just its first guard turns the rest into a body
                    # if-statement, retests truth values and may never advance.
                    test, body_start = parsed['test'], parsed['body']
                else:
                    test = values[-1]
                    if instructions[marker].opname == 'POP_JUMP_IF_TRUE':
                        test = ast.UnaryOp(op=ast.Not(), operand=test)
                    body_start = marker + 1
            else:
                test, body_start = ast.Constant(value=True), head
        back = max((index for index in range(body_start, natural)
                    if instructions[index].opname == 'JUMP_ABSOLUTE'
                    and instructions[index].argval == head_offset), default=natural)
        body = self._emit_loop_body(code, instructions, body_start, back, head_offset, ins.argval)
        orelse = self._emit_statements(code, instructions, start=pop + 1, end=stop)
        if target is None:
            stmts.append(ast.While(test=test, body=body, orelse=orelse))
        else:
            stmts.append(ast.For(target=target, iter=iterator, body=body, orelse=orelse))
        return max(1, stop - idx)

    def _iterable_merge(self, instructions, start, end):
        if start >= end or instructions[start].opname not in self._ITERABLE_JUMPS:
            return None
        furthest = instructions[start].offset
        for index in range(start, end):
            ins = instructions[index]
            if ins.opname == 'GET_ITER':
                if ins.offset >= furthest and index + 1 < end and instructions[index + 1].opname == 'FOR_ITER':
                    return index
                return None
            if ins.opname in self._ITERABLE_JUMPS:
                if not isinstance(ins.argval, int) or ins.argval <= ins.offset:
                    return None
                furthest = max(furthest, ins.argval)
            elif ins.opname not in self._IFEXP_EXPR_OPS:
                return None
        return None

    def _process_async_for(self, instr, instructions, idx, code, stack, stmts, limit=None):
        if (self.version == (3, 8) and stack and idx + 2 < len(instructions)
                and instructions[idx + 1].opname == 'SETUP_FINALLY'
                and instructions[idx + 2].opname == 'GET_ANEXT'):
            return self._legacy_async_for(instructions, idx, code, stack, stmts)
        return super()._process_async_for(instr, instructions, idx, code, stack, stmts, limit)

    def _legacy_async_for(self, instructions, idx, code, stack, stmts, exit_offset=None):
        head = idx + 1
        if head + 1 < len(instructions) and instructions[head].opname == 'LOAD_CONST' \
                and instructions[head + 1].opname == 'YIELD_FROM':
            head += 2  # 3.5/3.6 __aiter__ protocol, not a source-level await.
        if instructions[head].opname not in ('SETUP_EXCEPT', 'SETUP_FINALLY'):
            raise PycError('unsupported legacy async-for head')
        handler = self._find_target_idx(instructions, instructions[head].argval)
        if handler >= len(instructions):
            raise PycError('missing legacy async-for exhaustion handler')
        store = head + 2
        while store < handler and instructions[store].opname in ('LOAD_CONST', 'YIELD_FROM', 'POP_BLOCK'):
            store += 1
        target, after = self._parse_store_target(instructions, store)
        if target is None:
            raise PycError('missing async-for target')
        head_offset = instructions[head].offset
        if instructions[handler].opname == 'END_ASYNC_FOR':
            # 3.8: the setup's OWN handler (not the first END_ASYNC_FOR in the
            # body) is the exhaustion path. A break drops the live iterator
            # and jumps over this cleanup, and over the else suite if present.
            body_start, natural = after, handler + 1
            back = self._find_loop_body_end(instructions, head, body_start, handler)
            breaks = [self._find_target_idx(instructions, instructions[i].argval)
                      for i in range(body_start + 1, handler)
                      if instructions[i - 1].opname == 'POP_TOP'
                      and instructions[i].opname in ('JUMP_ABSOLUTE', 'JUMP_FORWARD')
                      and instructions[i].argval > instructions[handler].offset]
            stop = min(breaks, default=natural)
            exit_offset = (instructions[stop].offset if stop < len(instructions)
                           else instructions[-1].offset + 2)
        else:
            # 3.5--3.7: the loop block supplies the break destination. The
            # StopAsyncIteration handler supplies the different, normal edge.
            stop = self._find_target_idx(instructions, exit_offset)
            if (instructions[after].opname != 'POP_BLOCK'
                    or instructions[after + 1].opname != 'JUMP_FORWARD'):
                raise PycError('missing legacy async-for body jump')
            body_start = self._find_target_idx(instructions, instructions[after + 1].argval)
            handler_end = self._legacy_end(instructions, head)
            edge = instructions[handler_end - 1]
            if edge.opname in ('JUMP_ABSOLUTE', 'JUMP_FORWARD'):
                # On the inline handler CPython pops the loop block and jumps
                # to the else suite, while an unmatched exception reraises.
                natural = self._find_target_idx(instructions, edge.argval)
            elif edge.opname == 'POP_JUMP_IF_TRUE':
                # 3.7 places the success arm out of line after the body latch.
                cleanup = self._find_target_idx(instructions, edge.argval)
                while cleanup < stop and instructions[cleanup].opname in ('POP_TOP', 'POP_EXCEPT'):
                    cleanup += 1
                if cleanup >= stop or instructions[cleanup].opname != 'POP_BLOCK':
                    raise PycError('missing legacy async-for loop cleanup')
                natural = cleanup + 1
            else:
                raise PycError('unsupported legacy async-for exhaustion edge')
            back = max((i for i in range(body_start, natural)
                        if instructions[i].opname == 'JUMP_ABSOLUTE'
                        and instructions[i].argval == head_offset), default=natural)
        body = self._emit_loop_body(code, instructions, body_start, back, head_offset, exit_offset)
        orelse = self._emit_statements(code, instructions, start=natural, end=stop)
        stmts.append(ast.AsyncFor(target=target, iter=stack.pop(), body=body, orelse=orelse))
        return stop - idx

    def _legacy_try(self, instructions, idx, code, stack, stmts):
        entry = self._find_target_idx(instructions, instructions[idx].argval)
        end = self._legacy_end(instructions, idx)
        first = instructions[entry].opname
        is_except = first == 'DUP_TOP' or [ins.opname for ins in instructions[entry:entry + 3]] == ['POP_TOP'] * 3
        if not is_except:
            body = self._emit_statements(code, instructions, start=idx + 1, end=entry)
            keep = self._keep_clause_returns
            self._keep_clause_returns = True
            try:
                finalbody = self._emit_statements(code, instructions, start=entry, end=end)
            finally:
                self._keep_clause_returns = keep
            stmts.append(ast.Try(body=body or [ast.Pass()], handlers=[], orelse=[], finalbody=finalbody or [ast.Pass()]))
            self._handled_ranges.append((entry, end + 1))
            return end + 1 - idx
        pop = self._find_pop_block(instructions, idx, instructions[idx].argval)
        normal = next((i for i in range(pop + 1, entry)
                       if instructions[i].opname in ('JUMP_FORWARD', 'JUMP_ABSOLUTE')), None)
        normal_target = instructions[normal].argval if normal is not None else None
        body = self._emit_statements(code, instructions, start=idx + 1, end=normal if normal is not None else entry)
        handlers, current, merges = [], entry, []
        while current < end:
            name, exception = None, None
            if instructions[current].opname == 'DUP_TOP':
                guard = next(i for i in range(current + 1, end) if instructions[i].opname == 'JUMP_IF_NOT_EXC_MATCH')
                values = []
                self._emit_statements(code, instructions, start=current + 1, end=guard, out_stack=values)
                exception = values[-1]
                clause_stop = self._find_target_idx(instructions, instructions[guard].argval)
                start = guard + 1
                if instructions[start].opname == 'POP_TOP':
                    start += 1
                if instructions[start].opname in self._STORE_OPS:
                    name = instructions[start].argval
                    start += 1
                while start < clause_stop and instructions[start].opname == 'POP_TOP':
                    start += 1
            else:
                start, clause_stop = current + 3, end
            handler, exits = self._legacy_handler(instructions, start, clause_stop, code, name, normal_target)
            merges.extend(exits)
            handlers.append(ast.ExceptHandler(type=exception, name=name, body=handler or [ast.Pass()]))
            current = clause_stop
        post = max([end + 1] + merges)
        orelse = []
        if normal is not None:
            successful = self._find_target_idx(instructions, instructions[normal].argval)
            if end < successful < post:
                orelse = self._emit_statements(code, instructions, start=successful, end=post)
        stmts.append(ast.Try(body=body or [ast.Pass()], handlers=handlers, orelse=orelse, finalbody=[]))
        if normal is not None:
            self._handled_ranges.append((normal, normal + 1))
        self._handled_ranges.append((entry, post))
        return max(1, post - idx)

    def _legacy_handler(self, instructions, start, stop, code, name, normal_target):
        if name is not None and instructions[start].opname == 'SETUP_FINALLY':
            guard = start
            entry = self._find_target_idx(instructions, instructions[guard].argval)
            pop = self._find_pop_block(instructions, guard, instructions[guard].argval)
            body_start, body_end = guard + 1, min(pop, entry)
            cleanup_end = self._legacy_end(instructions, guard) + 1
            tail = cleanup_end
            # A pending return can occur before the out-of-line name cleanup.
            if any(ins.opname == 'RETURN_VALUE' for ins in instructions[pop:entry]):
                body_end = entry
        else:
            body_start, body_end = start, stop
            scan = start
            while scan < stop:
                if instructions[scan].opname in _SETUPS - {'SETUP_LOOP'}:
                    scan = self._legacy_end(instructions, scan) + 1
                    continue
                if instructions[scan].opname == 'POP_EXCEPT':
                    body_end = scan
                    break
                scan += 1
            tail = body_end
        values = []
        body = self._emit_statements(code, instructions, start=body_start, end=body_end, out_stack=values)
        merges = []
        index = tail
        while index < stop:
            ins = instructions[index]
            if ins.opname in ('JUMP_FORWARD', 'JUMP_ABSOLUTE'):
                aimed = self._find_target_idx(instructions, ins.argval)
                if aimed >= stop:
                    merges.append(aimed)
                elif ins.argval != normal_target:
                    stmt = self._classify_jump(instructions, ins)
                    if stmt is not None:
                        body.append(stmt)
                break
            # 3.8 places constant return loads AFTER POP_EXCEPT. They are real
            # source operands, unlike the skipped name-clearing finally block.
            consumed = self._process_instruction(ins, instructions, index, code, values, body, limit=stop)
            index += max(1, consumed or 1)
        return body, merges

    def _legacy_with(self, instructions, idx, code, stack, stmts):
        if not stack:
            raise PycError('missing context manager expression')
        context = stack.pop()
        entry = self._find_target_idx(instructions, instructions[idx].argval)
        end = self._legacy_end(instructions, idx)
        start = idx + 1
        optional, after = self._parse_store_target(instructions, start)
        if optional is not None:
            start = after
        elif instructions[start].opname == 'POP_TOP':
            start += 1
        pop = self._find_pop_block(instructions, idx, instructions[idx].argval)
        body_end = entry if any(ins.opname == 'RETURN_VALUE' for ins in instructions[pop:entry]) else pop
        body = self._emit_statements(code, instructions, start=start, end=body_end)
        cls = ast.AsyncWith if instructions[idx].opname == 'SETUP_ASYNC_WITH' else ast.With
        items = [ast.withitem(context_expr=context, optional_vars=optional)]
        line = getattr(instructions[idx], 'source_line', instructions[idx].line_no)
        if body and type(body[0]) is cls and getattr(body[0], '_src_line', None) == line:
            items.extend(body[0].items)
            body = body[0].body + body[1:]
        node = cls(items=items, body=body or [ast.Pass()])
        node._src_line = line
        stmts.append(node)
        self._handled_ranges.append((entry, end + 1))
        return end + 1 - idx
