import numpy as np
import pytest

from backend.embeddings import ROOT, encode


@pytest.mark.skipif(not (ROOT / '.local/model/model.onnx').is_file(), reason='Локальные веса не подготовлены')
def test_real_local_cpu_semantics():
    query, = encode(['подорожание заправки машин'], 'query')
    fuel, report = encode(['Рост стоимости дизельного топлива увеличивает затраты автопарка.',
                           'Опубликован новый порядок электронного документооборота.'], 'passage')
    assert len(query) == 384 and np.linalg.norm(query) == pytest.approx(1)
    assert np.dot(query, fuel) > np.dot(query, report)
