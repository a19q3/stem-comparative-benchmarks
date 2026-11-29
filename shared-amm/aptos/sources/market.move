module shared_amm::market {
    use std::signer;

    const EZERO: u64 = 2;
    const EBALANCE: u64 = 3;
    const EMINIMUM: u64 = 4;
    const EINVENTORY: u64 = 5;

    struct Pool has key {
        x: u64,
        y: u64,
    }

    struct Position has key {
        x: u64,
        y: u64,
    }

    struct Inventory has key {
        positions_left: u64,
    }

    fun init_module(publisher: &signer) {
        move_to(publisher, Pool { x: 1000000, y: 1000000 });
        move_to(publisher, Inventory { positions_left: 256 });
    }

    public entry fun open_position(trader: &signer) acquires Inventory {
        let inventory = borrow_global_mut<Inventory>(@shared_amm);
        assert!(inventory.positions_left > 0, EINVENTORY);
        inventory.positions_left = inventory.positions_left - 1;
        move_to(trader, Position { x: 40000, y: 0 });
    }

    public entry fun swap(trader: &signer, sell_y: bool, amount: u64, minimum: u64) acquires Pool, Position {
        let pool = borrow_global_mut<Pool>(@shared_amm);
        let position = borrow_global_mut<Position>(signer::address_of(trader));
        if (sell_y) {
            let received = output(pool.y, pool.x, position.y, amount, minimum);
            pool.y = pool.y + amount;
            pool.x = pool.x - received;
            position.y = position.y - amount;
            position.x = position.x + received;
        } else {
            let received = output(pool.x, pool.y, position.x, amount, minimum);
            pool.x = pool.x + amount;
            pool.y = pool.y - received;
            position.x = position.x - amount;
            position.y = position.y + received;
        }
    }

    fun output(sell: u64, buy: u64, balance: u64, amount: u64, minimum: u64): u64 {
        assert!(amount > 0 && sell > 0 && buy > 0, EZERO);
        assert!(balance >= amount, EBALANCE);
        let increased = sell + amount;
        let received = ((((amount as u128) * (buy as u128)) / (increased as u128)) as u64);
        assert!(received > 0 && received >= minimum, EMINIMUM);
        received
    }
}
