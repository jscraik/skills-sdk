# Out-of-scope decisions

**Edition:** 0.1 · **Status:** Maintained record · **Prepared:** 18 December 2026

**Form:** Reference

Each entry records an idea the SOP library has decided not to adopt, and why. Read this page before proposing a change under [Admit a change only for an observed failure](governance.md#admit-a-change-only-for-an-observed-failure). Reopen an entry only with new evidence, such as an observed failure the decision did not consider. Add an entry when a proposal is rejected, newest last.

## Universal length, count and heading limits <a href="#universal-length-count-and-heading-limits" id="universal-length-count-and-heading-limits"></a>

**Decided:** 11 December 2026, in the [skill-authoring comparison](changelog.md#skill-authoring-comparison-2026-12-11).

Fixed file lengths, question counts and source-specific headings stay local choices for each skill. Skills do different jobs, and a limit that suits one makes another drop required guidance. Measure length and growth as signals during the [per-skill disclosure check](validation-details.md#check-progressive-disclosure-for-each-skill). This does not limit how short the SOP pages themselves should be.

## Personas, voice and aesthetic preferences from other collections <a href="#personas-voice-and-aesthetic-preferences" id="personas-voice-and-aesthetic-preferences"></a>

**Decided:** 11 December 2026, in the same comparison.

Author personas, named-model preferences and house voice from other skill collections are not SDK requirements. They express one author's taste. Adopt a mechanism from them only when it answers an observed failure here.

## Storing private candidates as test fixtures <a href="#storing-private-candidates-as-test-fixtures" id="storing-private-candidates-as-test-fixtures"></a>

**Decided:** 18 December 2026, when the managed plugin checklist gained its known-bad fixture.

Do not commit a private plugin candidate to the SDK repository as a fixture, even when it shows a useful failure. The SDK repository is public and the candidate's licence may not permit redistribution. Reproduce the failure's shape in a synthetic fixture instead, as `tests/test_managed_plugin_checklist.py` does.

## A pattern lint for model-dated prompt text <a href="#pattern-lint-for-model-dated-prompt-text" id="pattern-lint-for-model-dated-prompt-text"></a>

**Decided:** 18 December 2026, when the [target model profile](target-models.md) was added.

A script that counts capitalised pressure words, hedged requirements, reasoning scaffolds, generic verification lines and dated model names was tried on 18 December 2026. Across the 9 skill files of the Review Evals 0.6.1 candidate (5,740 words), it found one hedge. It found nothing in the SDK's own authoring skill or SOPs. A check that finds almost nothing gives a false sense of coverage, while the rules that matter for the target models need judgement or a run on each model. Reopen this if a candidate shows these patterns.
