"""Batch 6 fuzzer field generators (poker word hooks + Scissors).

None of the batch-6 classes (Giraffe, Peacock, Pear, PeasOfAPod, Kadomatsu, Hanafuda,
LasVegas, Scissors) reads an exported item field: their hooks use only variables, levels,
the path's suits / sreps and plan constants.  So there is nothing to generate here.
"""

FIELD_GEN: dict = {}
