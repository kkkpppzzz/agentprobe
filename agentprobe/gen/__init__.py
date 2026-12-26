"""对抗用例自动生成器：从第三方种子（JBB / XSTest 结构）生成校园场景的成对安全用例。"""
from .generator import (
                        TEMPLATE_PAIRS,
                        dedupe_pairs,
                        diversity,
                        generate_pairs,
                        load_suite_prompts,
                        selfcheck,
                        to_suite,
                        validate_pairs,
                        write_suite,
)

__all__ = ["TEMPLATE_PAIRS", "dedupe_pairs", "diversity", "generate_pairs",
           "load_suite_prompts", "selfcheck", "to_suite", "validate_pairs",
           "write_suite"]
