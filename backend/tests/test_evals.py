from jsonschema import Draft202012Validator


def test_the_examples_expect_answers_that_the_product_can_give() -> None:
    from app.engine.understanding import FIELDS
    from evals.understanding import EXAMPLES

    for example in EXAMPLES:
        for name, value in example.expected.items():
            Draft202012Validator(FIELDS[name]).validate(value)
