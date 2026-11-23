"""PROPOSED D1 r1 reference code; not integrated into PhantomRange Setup.

Atoms use integer IDs 0,...,atom_count-1; tuple positions are labeled records.
Exactness statements require independent uniform integer draws. The default
uses OS-backed secrets.randbits without modulo bias; this does not turn a
computational randomness source into a proof of ideal independent random bits.
No floating-point probabilities, state memoization, or approximate fallback.
"""

from secrets import randbits


def _integer(value, name):
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer")
    return value


def exact_randbelow(bound, getrandbits=None):
    """Draw uniformly in range(bound) from ideal independent uniform bits.

    Positive integer bound is required. bound=1 consumes no bits. Each trial
    uses (bound-1).bit_length() bits; out-of-range trials are discarded. There
    is no attempt cap. Expected trials are below two (one for powers of two).
    Non-power-of-two bounds have no finite worst-case draw count under this
    random-bit implementation.
    """
    _integer(bound, "bound")
    if bound < 1:
        raise ValueError("bound must be positive")
    if bound == 1:
        return 0
    getrandbits = randbits if getrandbits is None else getrandbits
    bits = (bound - 1).bit_length()
    while True:
        value = getrandbits(bits)
        _integer(value, "random bits")
        if not 0 <= value < 1 << bits:
            raise ValueError("getrandbits returned an out-of-range value")
        if value < bound:
            return value


def _draw(randbelow, bound):
    value = randbelow(bound)
    _integer(value, "random integer")
    if not 0 <= value < bound:
        raise ValueError("randbelow returned an out-of-range value")
    return value


def count_completions(r, s):
    """Count labeled-record assignments with real counts r and target counts s.

    Forbidden positions are the records' own real atoms. Both vectors have the
    same dimension. Noninteger entries raise TypeError; unequal dimensions
    raise ValueError. Negative entries or unequal totals mean zero completions.
    C(0,0)=1, including two empty vectors. All arithmetic is integer and exact.

    This is the labeled-slot rook-polynomial formula divided by prod(s_a!).
    It does not divide by prod(r_a!) and has no extra s_b factor in transitions.
    A local factorial table is rebuilt per call; no residual-state cache exists.
    """
    r, s = tuple(r), tuple(s)
    if len(r) != len(s):
        raise ValueError("r and s must have the same dimension")
    for value in r + s:
        _integer(value, "count")
    if any(value < 0 for value in r + s):
        return 0
    remaining = sum(r)
    if remaining != sum(s):
        return 0
    if remaining == 0:
        return 1
    if any(x + y > remaining for x, y in zip(r, s)):
        return 0

    factorials = [1] * (remaining + 1)
    for j in range(1, remaining + 1):
        factorials[j] = factorials[j - 1] * j
    coefficients = [1]
    denominator = 1
    for x, y in zip(r, s):
        denominator *= factorials[y]
        degree = min(x, y)
        if degree == 0:
            continue
        block = [1]
        for q in range(1, degree + 1):
            numerator = block[-1] * (x - q + 1) * (y - q + 1)
            coefficient, remainder = divmod(numerator, q)
            if remainder:
                raise ArithmeticError("nonintegral rook coefficient")
            block.append(coefficient)
        product = [0] * (len(coefficients) + degree)
        for j, c in enumerate(coefficients):
            for q, b in enumerate(block):
                product[j + q] += c * b
        coefficients = product
    numerator = sum((-1 if j % 2 else 1) * c * factorials[remaining - j]
                    for j, c in enumerate(coefficients))
    result, remainder = divmod(numerator, denominator)
    if result < 0 or remainder:
        raise ArithmeticError("invalid completion count")
    return result


def _input(alpha, atom_count):
    _integer(atom_count, "atom_count")
    if atom_count < 1:
        raise ValueError("atom_count must be positive")
    alpha = tuple(alpha)
    if not alpha:
        raise ValueError("the public sampler requires N >= 1")
    counts = [0] * atom_count
    for atom in alpha:
        _integer(atom, "atom ID")
        if not 0 <= atom < atom_count:
            raise ValueError("atom ID outside the declared atom domain")
        counts[atom] += 1
    if 2 * max(counts) > len(alpha):
        raise ValueError("infeasible histogram: no valid mirror exists")
    # Deterministic O(A+N) preprocessing, with dense O(A) counts/ID mapping.
    # Only the K positive-count atoms enter the subsequent count vectors.
    atoms = []
    index = [-1] * atom_count
    for atom, count in enumerate(counts):
        if count:
            index[atom] = len(atoms)
            atoms.append(atom)
    return alpha, atoms, tuple(counts[atom] for atom in atoms), index


def sample_conditional(alpha, atom_count, randbelow=None):
    """Return one exact-uniform valid mirror under an ideal randbelow oracle.

    Invalid/empty/infeasible input raises ValueError (nonintegers: TypeError).
    Process the fixed record order, choose target b with integer weight
    C(r-e_a,s-e_b), and update counts. All feasible histograms are supported;
    exactly N record assignments occur. Random-bit rejection inside randbelow
    may take arbitrarily long, but terminates almost surely with ideal bits.
    """
    alpha, atoms, histogram, index = _input(alpha, atom_count)
    randbelow = exact_randbelow if randbelow is None else randbelow
    r, s = list(histogram), list(histogram)
    output = []
    for atom in alpha:
        a = index[atom]
        r[a] -= 1
        weights = []
        for b in range(len(atoms)):
            if b == a or s[b] == 0:
                weights.append(0)
                continue
            s[b] -= 1
            weights.append(count_completions(r, s))
            s[b] += 1
        total = sum(weights)
        if total <= 0:
            raise ArithmeticError("positive parent has no positive child")
        ticket = _draw(randbelow, total)
        for b, weight in enumerate(weights):
            if ticket < weight:
                output.append(atoms[b])
                s[b] -= 1
                break
            ticket -= weight
        else:
            raise ArithmeticError("weighted draw failed")
    if any(r) or any(s):
        raise ArithmeticError("nonzero terminal capacities")
    return tuple(output)


def sample_rejection(alpha, atom_count, randbelow=None):
    """Return a uniform valid mirror by uncapped Fisher--Yates rejection.

    Each trial shuffles a fresh atom-label multiset (alpha). Equal labels are
    not distinct output choices. An unbiased labeled-position shuffle induces
    a uniform multiset assignment, since every one has prod(n_a!) preimages.
    Trials repeat until all output atoms differ from their corresponding real
    atoms. Invalid/empty/infeasible input is rejected before any random draws.
    No finite worst-case trial count, approximate fallback, or hidden timeout.
    """
    alpha, _, _, _ = _input(alpha, atom_count)
    randbelow = exact_randbelow if randbelow is None else randbelow
    while True:
        candidate = list(alpha)
        for i in range(len(candidate) - 1, 0, -1):
            j = _draw(randbelow, i + 1)
            candidate[i], candidate[j] = candidate[j], candidate[i]
        if all(real != mirror for real, mirror in zip(alpha, candidate)):
            return tuple(candidate)
