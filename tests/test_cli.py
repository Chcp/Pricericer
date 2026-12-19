from pricer.cli import main


def test_phase1_offline(tmp_path, scryfall_file, fab_files, monkeypatch, capsys):
    monkeypatch.setenv("PRICER_HOME", str(tmp_path / "home"))
    gl = tmp_path / "gl.csv"
    gl.write_text(
        "Set,Set code,Card,Variant,Collector #,Finish,Rarity,Cash (AUD),Store credit (AUD),On hot list,"
        "Gameology sell price (AUD),Gameology stock,Set release date\n"
        "Star Trek,TRK,Watery Grave,\"Showcase, Surge Foil\",,Foil,Rare,78.62,90.41,,120.95,0,2026-11-13\n",
        encoding="utf-8",
    )
    rc = main(["phase1", "--scryfall-file", str(scryfall_file), "--fab-dir", str(fab_files[0].parent),
               "--gameology", str(gl), "--out", str(tmp_path / "rep")])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Matched 1 of 1 listings" in out
    main(["search", "watery", "grave"])
    out = capsys.readouterr().out
    assert "TRK #400 foil" in out and "buy cash AUD 78.62" in out
