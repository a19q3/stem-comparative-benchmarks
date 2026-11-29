module shared_amm::market;

const EWrongPool: u64 = 1;
const EZero: u64 = 2;
const EBalance: u64 = 3;
const EMinimum: u64 = 4;
const EInventory: u64 = 5;

public struct Pool has key {
    id: UID,
    x: u64,
    y: u64,
}

public struct Position has key {
    id: UID,
    pool: ID,
    x: u64,
    y: u64,
}

public struct Inventory has key {
    id: UID,
    pool: ID,
    positions_left: u64,
}

fun init(ctx: &mut TxContext) {
    let pool = Pool { id: object::new(ctx), x: 1000000, y: 1000000 };
    let pool_id = object::id(&pool);
    transfer::share_object(pool);
    transfer::transfer(
        Inventory { id: object::new(ctx), pool: pool_id, positions_left: 256 },
        ctx.sender(),
    );
}

public entry fun open_position(inventory: &mut Inventory, recipient: address, ctx: &mut TxContext) {
    assert!(inventory.positions_left > 0, EInventory);
    inventory.positions_left = inventory.positions_left - 1;
    transfer::transfer(
        Position { id: object::new(ctx), pool: inventory.pool, x: 40000, y: 0 },
        recipient,
    );
}

public entry fun swap(pool: &mut Pool, position: &mut Position, sell_y: bool, amount: u64, minimum: u64) {
    assert!(position.pool == object::id(pool), EWrongPool);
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
    assert!(amount > 0 && sell > 0 && buy > 0, EZero);
    assert!(balance >= amount, EBalance);
    let increased = sell + amount;
    let received = ((((amount as u128) * (buy as u128)) / (increased as u128)) as u64);
    assert!(received > 0 && received >= minimum, EMinimum);
    received
}
