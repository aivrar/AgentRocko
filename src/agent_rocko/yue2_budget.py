"""YuE2 context budgeting using its managed Qwen vocabulary.

The text/score prefix mirrors audio.cpp v0.9.3 pipeline.cpp and the publisher's
YuE2 tokenizer. Token counting does not load Torch, weights or CUDA.
"""
from __future__ import annotations

import base64
import json

INSTRUCTIONS = {
    'off': 'Generate music with codec tokens from the given conditions.',
    'melody': 'Generate a melody-only ABC transcription without chord symbols, then generate music with codec tokens from the given conditions.',
    'full': 'Generate a chord-annotated ABC transcription, then generate music with codec tokens from the given conditions.',
}


def remaining_budget(request, *, count_tokens, context_tokens, abc_max_tokens=4096):
    instruction = INSTRUCTIONS[request['planning']]
    text = f"{instruction}\n[Tags]\n{request['prompt']}\n[Lyrics]\n{request['lyrics']}\n"
    score_tokens = count_tokens(request['abc']) if request['abc'].strip() else 0
    prefix_tokens = 4 + count_tokens(text) + score_tokens
    negative_tokens = 4 + count_tokens(instruction) + score_tokens
    if request['cfg_scale'] != 1:
        prefix_tokens = max(prefix_tokens, negative_tokens)
    remaining = context_tokens - prefix_tokens - 1  # EOS headroom
    if remaining < 1:
        raise ValueError('Lyrics and score fill the YuE2 context; shorten them before generating')
    requested = round(request['max_duration_s'] * 25)
    frames = min(requested, remaining)
    if len(request['semantic_prefix']) > frames:
        raise ValueError('Saved music tokens exceed the context left by these lyrics and score')
    return {'context_tokens': context_tokens, 'prefix_tokens': prefix_tokens,
            'requested_duration_s': request['max_duration_s'], 'effective_max_duration_s': frames / 25,
            'semantic_max_tokens': frames, 'abc_max_tokens': min(abc_max_tokens, max(1, remaining - 3)),
            'duration_adjusted': frames < requested}


class Yue2Budget:
    def __init__(self, root):
        import tiktoken
        model = json.loads((root / 'sidecars/yue2-model-config.json').read_text())
        generation = json.loads((root / 'sidecars/yue2-generation-config.json').read_text())
        self.context = min(model['max_position_embeddings'], generation['context'])
        if type(self.context) is not int or not 128 <= self.context <= 24576:
            raise ValueError('YuE2 model context is outside the qualified native profile')
        ranks = {}
        for line in (root / 'sidecars/yue2-qwen.tiktoken').read_text().splitlines():
            token, rank = line.split()
            ranks[base64.b64decode(token, validate=True)] = int(rank)
        if len(ranks) != 151643:
            raise ValueError('YuE2 tokenizer vocabulary is incomplete')
        specials = ['<|endoftext|>', '<|im_start|>', '<|im_end|>', '<R>', '<S>', '<X>', '<mask>', '<sep>']
        specials += [f'<extra_{i}>' for i in range(200)]
        special_tokens = {name: 151643 + i for i, name in enumerate(specials)}
        special_tokens.update({'<abc>': 151847, '</abc>': 151848, '<music>': 151851, '</music>': 151852})
        pattern = r"(?i:'s|'t|'re|'ve|'m|'ll|'d)|[^\r\n\p{L}\p{N}]?\p{L}+|\p{N}| ?[^\s\p{L}\p{N}]+[\r\n]*|\s*[\r\n]+|\s+(?!\S)|\s+"
        self.encoder = tiktoken.Encoding('ar-yue2', pat_str=pattern, mergeable_ranks=ranks, special_tokens=special_tokens)
        self.abc_max = generation['abc']['max_tokens']

    def __call__(self, request):
        return remaining_budget(request, count_tokens=lambda text: len(self.encoder.encode(text, allowed_special='all')),
                                context_tokens=self.context, abc_max_tokens=self.abc_max)
