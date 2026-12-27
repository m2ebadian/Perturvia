import pytest

pytestmark = pytest.mark.usefixtures("act_for_a_user")


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e999"])
@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/v1/traces", '{"task": "analyze", "config": {"temperature": NUMBER}}'),
        ("/agents", '{"name": NUMBER}'),
    ],
)
def test_rejects_non_finite_numbers(client, path, body, number):
    # Sent as raw text because the client refuses to encode these numbers.
    response = client.post(
        path,
        content=body.replace("NUMBER", number),
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 422


def test_accepts_finite_floats(client):
    config = {"temperature": 0.25, "top_p": 1e-3}

    response = client.post("/v1/traces", json={"task": "analyze", "config": config})

    assert response.status_code == 201
    assert response.json()["config"] == config
