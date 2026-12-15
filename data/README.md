# Sample data (synthetic)

All companies, people and figures are fictional.

- `rfp/Agency_A_Programmatic_RFP_2027.xlsx`: the agency's RFP. 59 questions across 7 tabs plus an Instructions tab. Tab layouts vary on purpose (header row position, column names, section rows, extra columns) to test parsing.
- `kb/`: Company X's knowledge base. 9 docs in .md, .docx and .xlsx.
- `eval/answer_key.csv`: for each question, the expected confidence (high / review / none), key facts, expected sources, and why it should be flagged.

Planted problems: 10 review rows (conflicts, stale info, partial answers) and 5 rows with no answer in the KB.

Rebuild with `python scripts/build_sample_data.py`; check with `python scripts/check_sample_data.py`.
